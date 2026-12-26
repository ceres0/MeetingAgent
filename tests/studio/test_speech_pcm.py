"""Optional DSP checks. No weights, recordings or network required."""

import wave
from types import SimpleNamespace

import pytest

from meeting_agent.studio.speech_decode import (
    LIMIT,
    RATE,
    complete_prefix,
    has_modulation,
    transcribe,
    windows,
)
from meeting_agent.studio.speech_file import blocks, transcribe_file
from meeting_agent.studio.speech_import import SpeechError
from meeting_agent.studio.speech_packet import Transcript

np = pytest.importorskip("numpy")
pytest.importorskip("soundfile")
pytest.importorskip("soxr")


@pytest.mark.parametrize("mode,high", [("auto", 22), ("en_plus", 13)])
def test_every_sample_remainder_in_final_search(mode, high):
    x = np.random.default_rng(32).random(high * RATE + 200, dtype=np.float32)
    for size in range(1, 161):
        value = x[: high * RATE + size]
        result = list(windows(value, mode))
        assert len(result) == 2
        assert result[0][0] == 0 and result[0][1] == result[1][0]
        assert result[1][1] == len(value) and result[1][1] - result[1][0] >= 4 * RATE


@pytest.mark.parametrize("mode", ["en_plus", "auto"])
@pytest.mark.parametrize("tail", [1, 159, 32000])
def test_packet_cuts_have_no_dropped_or_repeated_samples(mode, tail):
    source = np.random.default_rng(324).integers(-24000, 24000, size=LIMIT + tail, dtype="<i2")
    pcm = source.tobytes()
    signal = source.astype("float32") / 32768
    pos = 0
    spans = []
    blocks = []
    while pos < len(source):
        data = pcm[2 * pos : 2 * pos + LIMIT]
        if len(source) - pos > LIMIT // 2:
            data = complete_prefix(data, mode)
            assert 70 * RATE < len(data) // 2 <= 92 * RATE
        blocks.append(data)
        n = len(data) // 2
        spans.extend((pos + a, pos + b) for a, b in windows(signal[pos : pos + n], mode))
        pos += n
    assert b"".join(blocks) == pcm
    assert spans == list(windows(signal, mode))


def test_stationary_noise_and_single_spikes_never_reach_model():
    offsets = np.arange(RATE * 8)
    x = np.random.default_rng(329).normal(0, 0.002, len(offsets))
    clicks = np.zeros(len(x))
    clicks[:: RATE // 3] = 0.3
    for s in [
        x,
        np.zeros_like(x),
        np.full(len(x), 0.03),
        clicks,
        np.sin(2 * np.pi * 60 * offsets / RATE) * 0.004,
    ]:
        assert not has_modulation(s)
        assert transcribe(None, np.rint(s * 32768).astype("<i2").tobytes()) == []
    x[2 * RATE : 3 * RATE] *= 10
    assert has_modulation(x)


@pytest.mark.parametrize("sample_rate", [8000, 16000, 44100, 48000])
def test_streamed_resampling_does_not_round_each_block(tmp_path, sample_rate):
    data = tmp_path / "in.wav"
    frames = sample_rate * 12 + 357
    with wave.open(str(data), "wb") as out:
        out.setnchannels(2)
        out.setframerate(sample_rate)
        out.setsampwidth(2)
        out.writeframes(bytes(4 * frames))
    chunks = list(blocks(data))
    assert len(chunks) == 3
    assert abs(sum(len(b) for b, _ in chunks) / 2 - frames / sample_rate * RATE) <= 1
    assert not any(b"".join(b for b, _ in chunks))

    def convert(pcm, mode, more):
        assert not more
        return {
            "mode": mode,
            "duration": len(pcm) / (2 * RATE),
            "cues": [{"start": 0.0, "end": 2.5, "text": "校正测试"}],
        }

    dest = tmp_path / "output.json"
    info = transcribe_file(SimpleNamespace(convert=convert, modes=["auto"]), "auto", data, dest)
    assert info["saved"] and info["cues"] == 1 and "校正" not in str(info)
    assert Transcript.model_validate_json(dest.read_text()).cues[0].end == 2.5


def test_excessive_channels_rejected(tmp_path):
    p = tmp_path / "bad.wav"
    with wave.open(str(p), "wb") as out:
        out.setnchannels(9)
        out.setframerate(16000)
        out.setsampwidth(2)
        out.writeframes(bytes(180))
    with pytest.raises(SpeechError, match="speech_file"):
        list(blocks(p))


def test_header_claiming_lost_audio_is_not_saved_as_success(tmp_path):
    path = tmp_path / "cut.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setframerate(RATE)
        out.setsampwidth(2)
        out.writeframes(bytes(RATE))
    path.write_bytes(path.read_bytes()[:-512])
    with pytest.raises(SpeechError, match="speech_file"):
        list(blocks(path))
