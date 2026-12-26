"""Emit only the final 129 seconds of a pinned *public development* session as PCM16."""

import sys

from scripts.public_eval.speech_data import RATE, mix_pcm, sha
from scripts.public_eval.speech_long import recordings


def sample():
    import soundfile as sf

    row, _, path = next(r for r in recordings() if r[0]["id"] == "L_R003S01C02")
    if sha(path) != row["sha256"]:
        raise ValueError("changed public speech fixture")
    length = 129 * RATE
    with sf.SoundFile(str(path)) as f:
        f.seek(f.frames - length)
        data = f.read(length, dtype="float32", always_2d=True)
    if len(data) != length:
        raise ValueError("short development clip")
    return mix_pcm(data)


if __name__ == "__main__":
    sys.stdout.buffer.write(sample())
