"""Read a local recording in bounded blocks and save a new, reviewable JSON draft."""

import os
import tempfile
from pathlib import Path

from meeting_agent.studio.speech_decode import LIMIT, RATE
from meeting_agent.studio.speech_import import SpeechError
from meeting_agent.studio.speech_packet import MAX_DURATION, Transcript

MAX_BYTES = 2 * 1024**3
ALLOWED = {"WAV", "WAVEX", "RF64", "FLAC", "AIFF", "MP3", "OGG"}


def blocks(source):
    import numpy as np
    import soundfile as sf
    import soxr

    if not source.is_file() or not 0 < source.stat().st_size <= MAX_BYTES:
        raise SpeechError("speech_file")
    # libsndfile may quietly shorten a truncated RIFF to the bytes on disk.
    with source.open("rb") as probe:
        header = probe.read(12)
    if (
        header[:4] == b"RIFF"
        and header[8:] == b"WAVE"
        and int.from_bytes(header[4:8], "little") + 8 > source.stat().st_size
    ):
        raise SpeechError("speech_file")
    with sf.SoundFile(str(source)) as audio:
        rate, channels = audio.samplerate, audio.channels
        if audio.format not in ALLOWED or not 1 <= channels <= 8 or not 8000 <= rate <= 96000:
            raise SpeechError("speech_file")
        if not 0 < audio.frames <= MAX_DURATION * rate:
            raise SpeechError("speech_length")
        resampler = soxr.ResampleStream(rate, RATE, 1) if rate != RATE else None
        remaining = audio.frames
        while remaining:
            data = audio.read(min(rate * 5, remaining), dtype="float32", always_2d=True)
            if not len(data) or not np.isfinite(data).all() or np.max(abs(data)) > 32:
                raise SpeechError("speech_file")
            remaining -= len(data)
            mono = data.mean(axis=1)
            if resampler:
                mono = resampler.resample_chunk(mono, last=not remaining)
            if len(mono):
                pcm = np.clip(np.rint(mono * 32768), -32768, 32767).astype("<i2")
                yield pcm.tobytes(), audio.frames / rate


def assemble(engine, mode, stream, progress=None):
    pending = bytearray()
    rows = []
    frames = 0
    size = 0
    total = None

    def drain(more):
        nonlocal frames, size
        draft = engine.convert(bytes(pending[:LIMIT]), mode, more)
        accepted = round(draft["duration"] * RATE)
        if not 0 < accepted <= len(pending) // 2 or (not more and accepted * 2 != len(pending)):
            raise SpeechError("speech_invalid")
        for cue in draft["cues"]:
            rows.append(
                {
                    "start": round(frames / RATE + cue["start"], 3),
                    "end": round(frames / RATE + cue["end"], 3),
                    "text": cue["text"],
                }
            )
            size += len(cue["text"].encode("utf-8"))
            if size > 850000 or len(rows) > 10000:
                raise SpeechError("speech_length")
        frames += accepted
        del pending[: accepted * 2]
        if progress:
            progress(frames / RATE, total)

    for chunk, duration in stream:
        total = duration
        pending.extend(chunk)
        if frames + len(pending) // 2 > RATE * MAX_DURATION:
            raise SpeechError("speech_length")
        while len(pending) > LIMIT:
            drain(True)
    if pending:
        drain(False)
    if not rows:
        raise SpeechError("no_speech")
    if total is None or abs(frames / RATE - total) > 1 / RATE:
        raise SpeechError("speech_file")
    result = Transcript(studio_audio="v1", mode=mode, duration=frames / RATE, cues=rows)
    if len(result.model_dump_json(exclude_none=True).encode()) > 850000:
        raise SpeechError("speech_length")
    return result


def transcribe_file(engine, mode, source: Path, dest: Path, progress=None):
    if (
        dest.suffix.lower() != ".json"
        or dest.exists()
        or dest.is_symlink()
        or not dest.parent.is_dir()
    ):
        raise SpeechError("speech_destination")
    if mode not in engine.modes:
        raise SpeechError("speech_mode")
    draft = assemble(engine, mode, blocks(source), progress)
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        temp = Path(work) / "draft"
        temp.write_text(draft.model_dump_json(exclude_none=True), encoding="utf-8")
        temp.chmod(0o600)
        os.link(temp, dest)
    return {"saved": True, "mode": mode, "seconds": draft.duration, "cues": len(draft.cues)}
