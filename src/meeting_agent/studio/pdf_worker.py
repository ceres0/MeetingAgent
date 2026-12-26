"""Isolated stdin/stdout helper. No site configuration, URL or user filename."""

import io
import json
import logging
import sys

MAX_BYTES = 8_000_000
MAX_PAGES = 120
MAX_TEXT = 500_000
MAX_PACKET = 850_000
MEMORY = 512 * 1024 * 1024
CPU_SECONDS = 12


def _limits():
    if sys.platform == "win32":
        return
    import resource

    limits = [
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_CPU, CPU_SECONDS),
    ]
    # Darwin does not implement a useful virtual address-space cap. The
    # parent watches resident memory on every platform, including macOS.
    if sys.platform.startswith("linux"):
        limits.append((resource.RLIMIT_AS, MEMORY))
    for key, cap in limits:
        soft, hard = resource.getrlimit(key)
        budget = min([cap, *[n for n in (soft, hard) if n != resource.RLIM_INFINITY]])
        resource.setrlimit(key, (budget, budget))


def read_pdf(content):
    from pypdf import PdfReader, apply_configuration

    if (
        len(content) > MAX_BYTES
        or not content.startswith(b"%PDF-")
        or b"%%EOF" not in content[-2048:]
    ):
        return {"error": "pdf_invalid"}
    with (
        apply_configuration(
            zlib_maximum_output_length=16_000_000,
            lzw_maximum_output_length=16_000_000,
            run_length_maximum_output_length=16_000_000,
            array_based_stream_maximum_output_length=16_000_000,
            maximum_declared_stream_length=16_000_000,
            stream_decoding_work_maximum_length=64_000_000,
            page_tree_maximum_entries=1024,
            page_tree_maximum_depth=25,
            xform_maximum_invocations_per_extraction=5000,
        ),
        PdfReader(
            io.BytesIO(content),
            root_object_recovery_limit=300,
            xref_stream_maximum_entries=100_000,
            xref_rebuild_maximum_entries=100_000,
        ) as reader,
    ):
        if reader.is_encrypted:
            return {"error": "pdf_locked"}
        if len(reader.pages) > MAX_PAGES:
            return {"error": "pdf_pages"}
        pages = []
        total = 0
        for page in reader.pages:
            # Text operators only. No rasterisation, attachments, actions,
            # form submission or retrieval of referenced resources.
            text = page.extract_text().replace("\x00", "\ufffd").strip()
            total += len(text)
            if total > MAX_TEXT:
                return {"error": "source_too_long"}
            pages.append(text)
        if not pages or not any(c.isalnum() for page in pages for c in page):
            return {"error": "pdf_no_text"}
        return {"pages": pages}


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        _limits()
        result = read_pdf(sys.stdin.buffer.read(MAX_BYTES + 1))
        wire = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
        if len(wire) > MAX_PACKET:
            wire = b'{"error":"source_too_long"}'
    except MemoryError:
        wire = b'{"error":"pdf_budget"}'
    except Exception:
        wire = b'{"error":"pdf_invalid"}'
    sys.stdout.buffer.write(wire)
