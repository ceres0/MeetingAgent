"""Small operational tools for the local studio. No remote meeting credentials."""

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import ExitStack, closing
from datetime import UTC, datetime
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.storage import _hash
from meeting_agent.studio.pdf_import import LIMIT as PDF_LIMIT
from meeting_agent.studio.pdf_import import PdfError, convert_pdf
from meeting_agent.studio.sources import Intake, SourcePart
from meeting_agent.studio.word_import import LIMIT as WORD_LIMIT
from meeting_agent.studio.word_import import WordError, convert_word

DATABASES = ("business.db", "checkpoints.db")
FORMATS = {
    ".pdf": "pdf_text",
    ".docx": "word_text",
    ".html": "html",
    ".htm": "html",
    ".txt": "text",
    ".md": "text",
    ".json": "json",
    ".srt": "srt",
    ".vtt": "vtt",
}


def intake_files(
    paths: list[Path],
    *,
    provider="file",
    external_id=None,
    revision="1",
    title=None,
    meeting_date=None,
    timezone=None,
    project_id=None,
    pdf_lines=False,
    pdf_keep_margins=False,
    pdf_skip_blank=False,
    word_timed=False,
    word_questions=False,
    markdown_speakers=False,
    word_allow_short=False,
) -> Intake:
    if not 1 <= len(paths) <= 12:
        raise ValueError("file_count")
    parts = []
    size = 0
    for path in paths:
        fmt = FORMATS.get(path.suffix.lower())
        if fmt == "text" and markdown_speakers:
            fmt = "speaker_md"
        if not fmt or not path.is_file():
            raise ValueError("file_type")
        with path.open("rb") as f:
            limit = {"pdf_text": PDF_LIMIT, "word_text": WORD_LIMIT}.get(fmt, 850_000 - size)
            data = f.read(limit + 1)
        if fmt == "pdf_text":
            if len(data) > PDF_LIMIT:
                raise PdfError("pdf_size")
            packet = convert_pdf(data)
            if packet["empty_pages"] and not pdf_skip_blank:
                raise PdfError("pdf_empty_page")
            data = json.dumps(
                {
                    "pages": packet["pages"],
                    "layout": "lines" if pdf_lines else "paragraphs",
                    "keep_margins": pdf_keep_margins,
                    "accept_empty": pdf_skip_blank,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        if fmt == "word_text":
            packet = convert_word(data)
            if "short_link" in packet["warnings"] and not word_allow_short:
                raise WordError("word_short_link")
            if word_questions and word_timed:
                raise WordError("word_modes")
            if word_questions:
                packet["selected"] = [s["prompt"] for s in packet.get("candidates", ())]
            packet["timed_headings"] = word_timed
            data = json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode()
        size += len(data)
        if size > 850_000:
            raise ValueError("size")
        parts.append(SourcePart(name=path.name, format=fmt, content=data.decode("utf-8-sig")))
    origin = (
        None
        if not external_id
        else {"provider": provider, "external_id": external_id, "revision": revision}
    )
    return Intake(
        parts=parts,
        title=title,
        meeting_date=meeting_date,
        meeting_timezone=timezone,
        project_id=project_id,
        origin=origin,
    )


def submit(client, packet: Intake, commit: bool):
    """Send only to the caller's local studio. Do not return private preview excerpts."""
    payload = packet.model_dump(mode="json")

    def post(suffix, body):
        response = client.post("/v1/studio/imports" + suffix, json=body)
        if response.status_code != 200:
            raise ValueError(f"HTTP_{response.status_code}")
        return response.json()

    preview = post("/preview", payload)
    if not commit:
        documents = [
            {
                "part": i,
                **{
                    k: part[k]
                    for k in (
                        "page_count",
                        "empty_pages",
                        "uncertain_pages",
                        "estimated_roles",
                        "removed_lines",
                        "possible_document",
                    )
                },
            }
            for i, part in enumerate(preview["parts"], 1)
            if part.get("page_count")
        ]
        return {
            key: preview[key] for key in ("char_count", "segment_count", "timed", "duplicate_id")
        } | {
            "preview": True,
            "part_count": len(preview["parts"]),
            "speaker_count": len(preview["speakers"]),
            **({"documents": documents} if documents else {}),
            **({"speaker_hints": preview["speaker_hints"]} if preview.get("speaker_hints") else {}),
            **(
                {
                    "heading_sources": [
                        {
                            "part": i,
                            **{k: v for k, v in p["speaker_md"].items() if k != "positions"},
                        }
                        for i, p in enumerate(preview["parts"], 1)
                        if "speaker_md" in p
                    ]
                }
                if any("speaker_md" in p for p in preview["parts"])
                else {}
            ),
            **(
                {
                    "word": [
                        {
                            "part": i,
                            "candidates": len(
                                json.loads(packet.parts[i - 1].content).get("candidates", [])
                            ),
                            "grouped": len(p["word"].get("sections", [])),
                            **{
                                key: p["word"][key]
                                for key in (
                                    "paragraphs",
                                    "tables",
                                    "rows",
                                    "cells",
                                    "warnings",
                                    "headings",
                                )
                            },
                        }
                        for i, p in enumerate(preview["parts"], 1)
                        if p.get("word")
                    ]
                }
                if any(p.get("word") for p in preview["parts"])
                else {}
            ),
        }
    return post(
        "",
        {
            **payload,
            "preview_hash": preview["preview_hash"],
            "idempotency_key": "connector:" + _hash([preview["preview_hash"], packet.project_id]),
        },
    )


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check(db):
    if (
        db.execute("PRAGMA quick_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("database_integrity")


def _safe_files(root):
    for name in DATABASES:
        p = root / name
        if p.is_symlink() or not p.is_file():
            raise ValueError("missing_database")


def _busy(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "meetings" not in tables:
        raise ValueError("wrong_database")
    for table in ("product_jobs", "studio_jobs"):
        if (
            table in tables
            and db.execute(
                f"SELECT 1 FROM {table} WHERE status IN ('queued','running') LIMIT 1"
            ).fetchone()
        ):
            raise ValueError("pending_job")
    if (
        "feishu_deliveries" in tables
        and db.execute("SELECT 1 FROM feishu_deliveries WHERE status='sending' LIMIT 1").fetchone()
    ):
        raise ValueError("pending_delivery")


def snapshot(source: Path, destination: Path, *, restore=False):
    """Create a new folder. A backup is never in-place, and is plain text SQLite.

    Take SQLite backups instead of copying an active database file without its
    WAL. Reserve both write locks before copying either file. An interrupted
    copy has no published manifest and cannot be restored as a complete pair.
    """
    destination = destination.absolute()
    source = source.resolve(strict=True)
    _safe_files(source)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("destination_exists")
    if restore:
        meta = source / "meeting-studio-backup.json"
        if not meta.is_file() or meta.is_symlink() or meta.stat().st_size > 10000:
            raise ValueError("missing_manifest")
        manifest = json.loads(meta.read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or manifest.get("schema") != 1
            or not isinstance(manifest.get("files"), dict)
        ):
            raise ValueError("invalid_manifest")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".studio-copy-") as tmp:
        stage = Path(tmp)
        if restore:
            # Restore only the named SQLite pair. Ignore all other files, paths
            # or journal sidecars in an incoming folder.
            for name in DATABASES:
                target = stage / name
                shutil.copyfile(source / name, target)
                target.chmod(0o600)
                if _digest(target) != manifest["files"].get(name):
                    raise ValueError("digest_mismatch")
                with closing(
                    sqlite3.connect(target.as_uri() + "?mode=ro&immutable=1", uri=True)
                ) as db:
                    _check(db)
                    if name == "business.db":
                        _busy(db)
        else:
            with ExitStack() as stack:
                for name in DATABASES:
                    guard = stack.enter_context(
                        closing(
                            sqlite3.connect(
                                (source / name).as_uri() + "?mode=rw", uri=True, timeout=2
                            )
                        )
                    )
                    guard.execute("BEGIN IMMEDIATE")
                    if name == "business.db":
                        _busy(guard)
                for name in DATABASES:
                    target = stage / name
                    with (
                        closing(
                            sqlite3.connect((source / name).as_uri() + "?mode=ro", uri=True)
                        ) as src,
                        closing(sqlite3.connect(target)) as dst,
                    ):
                        src.backup(dst)
                        dst.execute("PRAGMA journal_mode=DELETE")
                        _check(dst)
                    target.chmod(0o600)
            manifest = {
                "schema": 1,
                "version": __version__,
                "created_at": datetime.now(UTC).isoformat(),
                "files": {name: _digest(stage / name) for name in DATABASES},
            }
            meta = stage / "meeting-studio-backup.json"
            meta.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            meta.chmod(0o600)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError("destination_exists")
        os.rename(stage, destination)
    return {"status": "restored" if restore else "backed_up", "files": list(DATABASES)}
