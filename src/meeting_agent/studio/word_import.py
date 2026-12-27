"""Read a single Word document without retaining the zip file or opening Office."""

import json
import subprocess
import threading
from pathlib import Path

import psutil

from meeting_agent.studio import word_worker
from meeting_agent.studio.bounded_worker import run_worker
from meeting_agent.studio.word_sections import suggestions
from meeting_agent.studio.word_text import WordText

MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PATH = "/v1/studio/imports/word"
LIMIT = word_worker.MAX_BYTES
TIMEOUT = 9.0
_SLOTS = threading.BoundedSemaphore(2)
_CODES = {
    "word_macro",
    "word_no_text",
    "word_layout",
    "word_invalid",
    "word_size",
    "word_budget",
    "source_too_long",
}


class WordError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def convert_word(data):
    if len(data) > LIMIT:
        raise WordError("word_size")
    if not data.startswith(b"PK\x03\x04"):
        raise WordError("word_invalid")
    if not _SLOTS.acquire(blocking=False):
        raise WordError("word_busy")
    try:
        result = run_worker(
            [str(Path(word_worker.__file__).resolve())],
            data,
            timeout=TIMEOUT,
            memory=word_worker.MEMORY,
            max_output=word_worker.MAX_PACKET,
            error=WordError,
            prefix="word",
        )
        if not isinstance(result, dict):
            raise WordError("word_invalid")
        if result.get("error") in _CODES:
            raise WordError(result["error"])
        packet = WordText.model_validate(result)
        if packet.timed_headings or packet.candidates or packet.selected:
            raise WordError("word_invalid")
        payload = packet.model_dump(exclude_none=True, exclude={"selected", "candidates"})
        if proposals := suggestions(packet.blocks):
            payload["candidates"] = proposals
        if (
            len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
            > word_worker.MAX_PACKET
        ):
            raise WordError("source_too_long")
        return payload
    except WordError:
        raise
    except (
        OSError,
        ValueError,
        TypeError,
        RecursionError,
        psutil.Error,
        subprocess.SubprocessError,
    ):
        raise WordError("word_invalid") from None
    finally:
        _SLOTS.release()
