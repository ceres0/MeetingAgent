"""Deterministic source windows and conservative candidate grouping.

Offsets are Python Unicode code points, with half-open ranges. Window context
may overlap; coverage is counted only from successfully extracted core ranges.
"""
from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right

from meeting_agent.evidence_units import _LINE_BREAK


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def plan_windows(text: str, source_revision: str, *, core_chars: int, overlap_chars: int) -> list[dict]:
    if core_chars < 1 or overlap_chars < 0:
        raise ValueError("invalid scan window configuration")
    windows = []
    start = 0
    while start < len(text):
        end = min(len(text), start + core_chars)
        # Prefer a complete speaker turn, without allowing oversized cores.
        if end < len(text):
            boundary = text.rfind("\n", start + core_chars // 2, end)
            if boundary > start:
                end = boundary + 1
        context_start, context_end = max(0, start - overlap_chars), min(len(text), end + overlap_chars)
        identity = {"source_revision": source_revision, "core_start": start, "core_end": end,
                    "context_start": context_start, "context_end": context_end}
        windows.append({"window_id": "w_" + fingerprint(identity)[:24], **identity,
                        "input_fingerprint": fingerprint({**identity, "text": text[context_start:context_end]}),
                        "status": "planned"})
        start = end
    return windows


def window_evidence(meeting: dict, window: dict, *, max_piece_chars: int = 400) -> list[dict]:
    """Build exact source pieces; no model-generated coordinates are trusted."""
    text = meeting["transcript"]
    left, right = window["context_start"], window["context_end"]
    evidence = []
    line_ends = [match.end() for match in _LINE_BREAK.finditer(text)]
    pos = left
    while pos < right:
        end = min(right, pos + max_piece_chars)
        newline = _LINE_BREAK.search(text, pos, end)
        if newline is not None:
            end = newline.end()
        if end < len(text) and text[end - 1:end + 1] == "\r\n":
            end -= 1
        body = text[pos:end]
        if len(body.strip()) >= 4:
            evidence.append({
                "chunk_id": "scan_" + fingerprint([meeting["source_revision"], pos, end])[:32],
                "meeting_id": meeting["meeting_id"], "ordinal": len(evidence), "text": body,
                "line_start": bisect_right(line_ends, pos) + 1,
                "line_end": bisect_left(line_ends, end) + 1,
                "char_start": pos, "char_end": end,
                "workspace_id": meeting["workspace_id"], "source_revision": meeting["source_revision"],
                "segments": [{**segment, "char_start": max(pos, segment["char_start"]), "char_end": min(end, segment["char_end"])}
                             for segment in meeting.get("segments", []) if segment["char_start"] < end and segment["char_end"] > pos],
            })
        pos = end
    return evidence


def coverage(windows: list[dict], source_length: int) -> dict:
    intervals = sorted((w["core_start"], w["core_end"]) for w in windows if w["status"] == "extracted")
    total, previous_end = 0, 0
    for start, end in intervals:
        total += max(0, end - max(start, previous_end))
        previous_end = max(previous_end, end)
    return {"processed_chars": total, "total_chars": source_length,
            "coverage_ratio": total / source_length if source_length else 1.0,
            "scan_complete": total == source_length and all(w["status"] == "extracted" for w in windows),
            "window_count": len(windows), "extracted_windows": len(intervals),
            "failed_windows": sum(w["status"] == "failed" for w in windows)}


def candidate_groups(candidates: list[dict], evidence: list[dict] | None = None,
                     source_revision: str | None = None) -> list[list[dict]]:
    """Group source action overlaps, grounded phrases and explicit relations.

    Equal titles remain a compatibility review hint, never a deduplication key.
    Different source occurrences remain separate candidates. A model must justify
    changes using each group's original evidence and a complete disposition ledger.
    """
    from meeting_agent.action_reconciliation import group_scan_candidates

    return group_scan_candidates(candidates, evidence, source_revision)
