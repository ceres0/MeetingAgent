"""Isolated CLI child. Accept only bounded PCM over stdin. Write JSON over stdout."""

import json
import sys
from pathlib import Path

from meeting_agent.studio.speech_decode import LIMIT, RATE, complete_prefix, recognizer, transcribe


def limits():
    if sys.platform == "win32":
        return
    import resource

    for key, limit in [
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_CPU, 150),
    ]:
        soft, hard = resource.getrlimit(key)
        bound = min(limit, *[x for x in (soft, hard, limit) if x != resource.RLIM_INFINITY])
        resource.setrlimit(key, (bound, bound))


def main():
    limits()
    mode = sys.argv[2]
    pcm = sys.stdin.buffer.read(LIMIT + 1)
    if not 0 < len(pcm) <= LIMIT or len(pcm) % 2:
        raise ValueError("speech_pcm")
    if sys.argv[3] == "more":
        pcm = complete_prefix(pcm, mode)
    rec = recognizer(Path(sys.argv[1]), mode)
    return {
        "studio_audio": "v1",
        "mode": mode,
        "duration": len(pcm) / (2 * RATE),
        "cues": transcribe(rec, pcm, mode),
    }


if __name__ == "__main__":
    try:
        packet = main()
    except (ImportError, OSError, ValueError, RuntimeError):
        packet = {"error": "speech_unavailable"}
    sys.stdout.buffer.write(json.dumps(packet, ensure_ascii=False, allow_nan=False).encode("utf-8"))
