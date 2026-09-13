"""Normalize corpus annotations as data while retaining exact transcript evidence.

Offsets are half-open Python string offsets, not UTF-8 byte offsets. Source
instructions, examples, and reference model output never become annotations.
"""

import re
from copy import deepcopy

_SEGMENT_ID = re.compile(r"seg-[0-9]{4,}\Z")
_PREFIX = re.compile(
    r"[ \t]*(?:\[(?P<at>[^\]\r\n]+)\][ \t]*)?"
    r"(?:(?P<speaker>[^:：\r\n]+?)[:：][ \t]*)?\Z"
)
_TIMESTAMP = re.compile(r"\[(?P<at>[^\]\r\n]+)\][ \t]*")
_SPEAKER = re.compile(r"(?P<speaker>[^:：\r\n]+?)[:：][ \t]*")
_KINDS = ("decisions", "action_items", "risks")
_AMI_ORIGINS = frozenset({"ami", "ami_corpus_annotation_import"})
_REFERENCE_METADATA_FIELDS = (
    "_source", "_note", "source", "annotator", "annotation_source", "meeting_id", "language",
)


def _source_lines(transcript: str) -> list[dict]:
    """Keep physical line positions and original CRLF/Unicode offsets."""
    lines, offset = [], 0
    for number, raw in enumerate(transcript.splitlines(keepends=True), start=1):
        text = raw.rstrip("\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")
        if text.strip():
            lines.append({"text": text, "line_number": number, "offset": offset})
        offset += len(raw)
    return lines


def _parsed_line(line: dict, segment_id: str) -> dict:
    text, start, at, speaker = line["text"], 0, None, None
    timestamp = _TIMESTAMP.match(text)
    if timestamp:
        at, start = timestamp["at"], timestamp.end()
    who = _SPEAKER.match(text, start)
    if who:
        speaker, start = who["speaker"].strip(), who.end()
    return {
        "segment_id": segment_id, "text": text[start:], "speaker": speaker,
        "at": at, "line_number": line["line_number"],
        "char_start": line["offset"] + start, "char_end": line["offset"] + len(text),
    }


def _segments(transcript: str, labels: dict, issues: list[dict]) -> list[dict]:
    lines = _source_lines(transcript)
    declared = labels.get("segment_count")
    if declared is not None and (type(declared) is not int or declared != len(lines)):
        issues.append({"code": "segment_count_mismatch"})
    if "segment_index" not in labels:
        return [_parsed_line(line, f"seg-{index:04d}") for index, line in enumerate(lines)]

    index = labels["segment_index"]
    if not isinstance(index, list):
        issues.append({"code": "invalid_segment_index"})
        return []
    if len(index) != len(lines):
        issues.append({"code": "segment_index_length_mismatch"})
    result = []
    for ordinal, row in enumerate(index):
        if not isinstance(row, dict):
            issues.append({"code": "invalid_segment_index_entry"})
            continue
        sid, text = row.get("segment_id"), row.get("text")
        if not isinstance(sid, str) or not _SEGMENT_ID.fullmatch(sid):
            issues.append({"code": "invalid_segment_id"})
            continue
        if ordinal >= len(lines):
            issues.append({"code": "segment_line_missing", "segment_id": sid})
            continue
        line = lines[ordinal]
        if not isinstance(text, str) or not text or not line["text"].endswith(text):
            issues.append({"code": "segment_text_mismatch", "segment_id": sid})
            continue
        # Match only this physical line. An index cannot relocate its evidence
        # to an identical sentence elsewhere in the transcript.
        start = len(line["text"]) - len(text)
        prefix = _PREFIX.fullmatch(line["text"][:start])
        if prefix is None:
            issues.append({"code": "segment_text_mismatch", "segment_id": sid})
            continue
        result.append({
            "segment_id": sid, "text": text,
            "speaker": prefix["speaker"].strip() if prefix["speaker"] else None,
            "at": prefix["at"], "line_number": line["line_number"],
            "char_start": line["offset"] + start,
            "char_end": line["offset"] + len(line["text"]),
        })
    return result


def _review_status(labels: dict, origin: str) -> str:
    if labels.get("_status") == "todo":
        return "unlabeled"
    provenance = " ".join(str(labels.get(key, "")) for key in (
        "_note", "source", "_source", "annotator", "annotation_source",
    ))
    if "_ai_reference" in labels or "claude" in provenance.casefold():
        return "model_assisted_unreviewed"
    if origin.casefold() in _AMI_ORIGINS:
        return "source_corpus_reference"
    return "unverified"


def _citation(raw: object, aid: str, by_id: dict[str, list[dict]], issues: list[dict]) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    sid, quote = raw.get("segment_id"), raw.get("quote")
    result = {"segment_id": sid if isinstance(sid, str) else None,
              "quote": quote if isinstance(quote, str) else None, "status": "unmatched"}
    issue = {"annotation_id": aid}
    if isinstance(sid, str):
        issue["segment_id"] = sid
    if not isinstance(sid, str) or not _SEGMENT_ID.fullmatch(sid):
        issues.append({"code": "invalid_segment_id", **issue})
        return result
    if not isinstance(quote, str) or not quote.strip():
        issues.append({"code": "invalid_quote", **issue})
        return result
    candidates = by_id.get(sid, [])
    if not candidates:
        issues.append({"code": "unknown_segment_id", **issue})
        return result
    if len(candidates) != 1:
        issues.append({"code": "duplicate_segment_id", **issue})
        return result
    segment = candidates[0]
    spans, start = [], 0
    while (found := segment["text"].find(quote, start)) >= 0:
        spans.append({"char_start": segment["char_start"] + found,
                      "char_end": segment["char_start"] + found + len(quote)})
        start = found + 1  # Overlapping occurrences count as ambiguous too.
    if not spans:
        issues.append({"code": "quote_not_found", **issue})
    elif len(spans) == 1:
        result.update(status="matched", **spans[0])
    else:
        result.update(status="ambiguous", candidate_spans=spans)
        issues.append({"code": "ambiguous_quote", **issue})
    return result


def normalize_annotations(
    transcript: str, labels: dict, *, source_member: str, origin: str, visibility: str,
) -> dict:
    """Return evidence-preserving references, without promoting them to QA gold.

    A ``done`` marker describes the package's declared completion status, not
    proof of human review. Empty ``todo`` sections remain unlabeled.
    """
    issues: list[dict] = []
    segments = _segments(transcript, labels, issues)
    by_id: dict[str, list[dict]] = {}
    for segment in segments:
        by_id.setdefault(segment["segment_id"], []).append(segment)
    for sid, entries in by_id.items():
        if len(entries) > 1:
            issues.append({"code": "duplicate_segment_id", "segment_id": sid})

    items = []
    for kind in _KINDS:
        section = labels.get(kind, [])
        if not isinstance(section, list):
            issues.append({"code": "invalid_annotation_section"})
            continue
        for ordinal, raw in enumerate(section):
            aid = f"{kind}-{ordinal:04d}"
            if not isinstance(raw, dict):
                issues.append({"code": "invalid_annotation", "annotation_id": aid})
                continue
            text = raw.get("text")
            if not isinstance(text, str) or not text.strip():
                issues.append({"code": "invalid_annotation_text", "annotation_id": aid})
            item = {"annotation_id": aid, "kind": kind,
                    "text": text if isinstance(text, str) else ""}
            if kind == "risks":
                item["source_kind"] = deepcopy(raw.get("kind"))
            for key in ("owner", "due_date"):
                value = raw.get(key)
                item[key] = value if isinstance(value, str) else None
                if value is not None and not isinstance(value, str):
                    issues.append({"code": f"invalid_{key}", "annotation_id": aid})
            citations = raw.get("citations", [])
            if not isinstance(citations, list):
                issues.append({"code": "invalid_citations", "annotation_id": aid})
                citations = []
            if not citations:
                issues.append({"code": "missing_evidence", "annotation_id": aid})
            item["citations"] = [_citation(c, aid, by_id, issues) for c in citations]
            items.append(item)
    summary = labels.get("summary", [])
    if not isinstance(summary, list):
        issues.append({"code": "invalid_summary"})
        summary = []
    return {
        "source_member": source_member, "origin": origin, "visibility": visibility,
        "declared_status": labels.get("_status"),
        "review_status": _review_status(labels, origin),
        "segments": segments, "items": items, "issues": issues,
        "summary": deepcopy(summary),
        "reference_metadata": {
            key: deepcopy(labels[key]) for key in _REFERENCE_METADATA_FIELDS if key in labels
        },
        "ai_reference": deepcopy(labels.get("_ai_reference")),
    }
