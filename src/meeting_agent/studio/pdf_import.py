"""Extract a bounded PDF without storing the original or inheriting app secrets."""

import subprocess
import threading
from pathlib import Path

import psutil

from meeting_agent.studio import pdf_worker
from meeting_agent.studio.bounded_worker import run_worker

PATH = "/v1/studio/imports/pdf"
LIMIT = pdf_worker.MAX_BYTES
TIMEOUT = 16.0
_SLOTS = threading.BoundedSemaphore(2)
_ERRORS = {"pdf_invalid", "pdf_budget", "source_too_long", "pdf_pages", "pdf_no_text", "pdf_locked"}


class PdfError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _run(data):
    return run_worker(
        [str(Path(pdf_worker.__file__).resolve())],
        data,
        timeout=TIMEOUT,
        memory=pdf_worker.MEMORY,
        max_output=pdf_worker.MAX_PACKET,
        error=PdfError,
        prefix="pdf",
    )


def convert_pdf(data):
    if not data.startswith(b"%PDF-") or len(data) > LIMIT:
        raise PdfError("pdf_invalid")
    if not _SLOTS.acquire(blocking=False):
        raise PdfError("pdf_busy")
    try:
        try:
            result = _run(data)
        except PdfError:
            raise
        except (OSError, ValueError, psutil.Error, subprocess.SubprocessError):
            raise PdfError("pdf_invalid") from None
        if not isinstance(result, dict):
            raise PdfError("pdf_invalid")
        if result.get("error") in _ERRORS:
            raise PdfError(result["error"])
        pages = result.get("pages")
        if (
            not isinstance(pages, list)
            or not 1 <= len(pages) <= pdf_worker.MAX_PAGES
            or not all(isinstance(p, str) for p in pages)
        ):
            raise PdfError("pdf_invalid")
        return {
            "pages": pages,
            "empty_pages": [i for i, p in enumerate(pages, 1) if not p.strip()],
            "uncertain_pages": [i for i, p in enumerate(pages, 1) if "\ufffd" in p],
        }
    finally:
        _SLOTS.release()
