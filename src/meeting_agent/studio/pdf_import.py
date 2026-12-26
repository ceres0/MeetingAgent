"""Extract a bounded PDF without storing the original or inheriting app secrets."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from meeting_agent.studio import pdf_worker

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
    deadline = time.monotonic() + TIMEOUT
    env = (
        {"SYSTEMROOT": os.environ["SYSTEMROOT"]}
        if os.name == "nt" and "SYSTEMROOT" in os.environ
        else {}
    )
    with subprocess.Popen(
        [sys.executable, "-I", "-B", str(Path(pdf_worker.__file__).resolve())],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    ) as child:
        try:
            watch = psutil.Process(child.pid)
            if time.monotonic() >= deadline:
                raise PdfError("pdf_timeout")
            if watch.memory_info().rss > pdf_worker.MEMORY:
                raise PdfError("pdf_budget")
            done = threading.Event()

            def monitor():
                while not done.wait(0.08):
                    try:
                        if watch.memory_info().rss <= pdf_worker.MEMORY:
                            continue
                    except psutil.NoSuchProcess:
                        return
                    except psutil.Error:
                        pass
                    child.kill()
                    return

            watcher = threading.Thread(target=monitor, daemon=True)
            watcher.start()
            try:
                # One call owns the entire input. A short communicate()
                # timeout followed by a read-only retry can leave a large
                # pipe unwritten when the interpreter takes time to start.
                content, _ = child.communicate(
                    data, timeout=max(0.001, deadline - time.monotonic())
                )
            except subprocess.TimeoutExpired:
                raise PdfError("pdf_timeout") from None
            finally:
                done.set()
                watcher.join()
            if child.returncode or len(content) > pdf_worker.MAX_PACKET:
                raise PdfError("pdf_budget")
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
    return json.loads(content)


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
