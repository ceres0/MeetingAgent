"""Opt-in transcription. No persistent jobs or audio on disk in the web service."""

import importlib.util
import subprocess
import threading
from pathlib import Path

import psutil

from meeting_agent.studio.bounded_worker import run_worker
from meeting_agent.studio.speech_decode import LIMIT, MAX_SECONDS, MODES, RATE
from meeting_agent.studio.speech_models import PARAKEET, SENSE
from meeting_agent.studio.speech_packet import Transcript

PATH = "/v1/studio/imports/audio"
MIME = "application/vnd.meetingstudio.pcm16"
_SLOT = threading.BoundedSemaphore(1)


class SpeechError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class LocalSpeech:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        if any(importlib.util.find_spec(name) is None for name in ("numpy", "sherpa_onnx")):
            raise SpeechError("speech_dependencies")
        self.packs = []
        for pack in (SENSE, PARAKEET):
            if (self.root / pack.directory).exists():
                pack.check(self.root)
                self.packs.append(pack)
        if not self.packs:
            raise SpeechError("speech_files")
        self.modes = [name for name, pack in MODES.items() if pack in self.packs]

    def info(self):
        return {
            "modes": self.modes,
            "seconds": MAX_SECONDS,
            "sample_rate": RATE,
            "credits": [pack.credit for pack in self.packs],
        }

    def convert(self, pcm, mode, more=False):
        if mode not in self.modes:
            raise SpeechError("speech_mode")
        if not 0 < len(pcm) <= LIMIT or len(pcm) % 2 or (more and len(pcm) != LIMIT):
            raise SpeechError("speech_pcm")
        if not _SLOT.acquire(blocking=False):
            raise SpeechError("speech_busy")
        try:
            raw = run_worker(
                [
                    "-m",
                    "meeting_agent.studio.speech_worker",
                    str(self.root),
                    mode,
                    "more" if more else "end",
                ],
                pcm,
                timeout=90,
                memory=(2600 if mode == "en_plus" else 1300) * 1024**2,
                max_output=256000,
                error=SpeechError,
                prefix="speech",
            )
            if raw == {"error": "speech_unavailable"}:
                raise SpeechError("speech_unavailable")
            draft = Transcript.model_validate(raw)
            expected = len(pcm) / (2 * RATE)
            valid = (
                (
                    MAX_SECONDS - 26 < draft.duration <= MAX_SECONDS - 4
                    and draft.duration == round(draft.duration, 2)
                )
                if more
                else draft.duration == expected
            )
            if not valid or draft.mode != mode or draft.selection is not None:
                raise SpeechError("speech_invalid")
            return draft.model_dump(exclude_none=True)
        except SpeechError:
            raise
        except (OSError, ValueError, psutil.Error, subprocess.SubprocessError):
            raise SpeechError("speech_invalid") from None
        finally:
            _SLOT.release()
