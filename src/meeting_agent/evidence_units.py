"""Deterministic citation choices cut only from the supplied retrieval context.

Quotes are contiguous, unmodified Python character spans. Coordinates address
the original transcript: characters are zero-based and half-open; lines are
one-based and inclusive. The model selects identifiers, never rewrites quotes.
"""

import hashlib
import json
import re
from bisect import bisect_left, bisect_right
from copy import deepcopy

from meeting_agent.schemas import Chunk, TranscriptSegment

_LINE_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_SENTENCE_END = re.compile(r"[。！？；](?:[ \t]+)?|[.!?;](?:[ \t]+|$)")
_UNIT_FIELDS = (
    "meeting_id", "chunk_id", "quote", "char_start", "char_end", "line_start", "line_end",
)


def _integer(value: object, *, minimum: int = 0) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _identifier(unit: dict) -> str:
    identity = ["evidence-unit-v1", *(unit[key] for key in _UNIT_FIELDS)]
    if unit.get("source_metadata"):
        identity.append({"source_metadata": unit["source_metadata"]})
    for key in ("workspace_id", "source_revision"):
        if unit.get(key) is not None:
            identity.append({key: unit[key]})
    content = json.dumps(identity,
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "eu_" + hashlib.sha256(content.encode("utf-8")).hexdigest()[:24]


def _source_metadata(chunk: dict, start: int, end: int) -> list[dict]:
    """Clip annotation characters, keeping recorded times at their source scope.

    Character cuts cannot establish a word's exact recording time. These times
    remain anchors from the enclosing source annotation, without interpolation.
    """
    result = []
    annotations = chunk.get("segments", [])
    if annotations:
        for raw in annotations:
            segment = TranscriptSegment.model_validate(raw)
            low, high = max(start, segment.char_start), min(end, segment.char_end)
            values = segment.model_dump(exclude_none=True, exclude={"char_start", "char_end"})
            if low >= high or not values:
                continue
            row = {"char_start": low, "char_end": high, **values}
            if segment.timestamp_start is not None or segment.timestamp_end is not None:
                row["timestamp_basis"] = "source_segment_recording_seconds"
            result.append(row)
    else:
        # Older callers can supply chunk summaries without per-turn annotations.
        # Preserve that coarser provenance instead of inventing speaker spans.
        values = {key: chunk[key] for key in (
            "speaker", "speakers", "topic", "timestamp_start", "timestamp_end",
        ) if chunk.get(key) is not None and chunk.get(key) != []}
        if values:
            row = {"char_start": start, "char_end": end, "metadata_scope": "source_chunk", **values}
            if chunk.get("timestamp_start") is not None or chunk.get("timestamp_end") is not None:
                row["timestamp_basis"] = "source_chunk_recording_seconds"
            result.append(row)
    return result


def _line_spans(text: str, max_chars: int) -> list[tuple[int, int]]:
    """Retain full source lines when possible; split a long line at real offsets."""
    spans: list[tuple[int, int]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        start = 0
        while start < len(line):
            end = min(start + max_chars, len(line))
            if end < len(line):
                boundaries = list(_SENTENCE_END.finditer(line, start, end))
                if boundaries and boundaries[-1].end() - start >= max_chars // 2:
                    end = boundaries[-1].end()
                # Keep CRLF a single source line ending, including a hard cut.
                if line[end - 1:end + 1] == "\r\n":
                    end -= 1
                # Avoid leaving a short otherwise uncitable fragment. This only
                # moves the source boundary; it never adds or rewrites text.
                if 0 < len(line[end:].strip()) < 4:
                    while end > start + 4 and len(line[end:].strip()) < 4:
                        end -= 1
                    if line[end - 1:end + 1] == "\r\n":
                        end -= 1
            spans.append((offset + start, offset + end))
            start = end
        offset += len(line)
    return spans


def build_evidence_units(evidence: list[dict | Chunk], *, max_unit_chars: int = 800) -> list[dict]:
    """Create stable citation units from already budgeted, single-meeting context.

    Each unit contains ``unit_id``, ``meeting_id``, ``chunk_id``, ``quote`` and
    character/line start/end coordinates. Adjacent source lines are packed to
    avoid repeating context in the model payload; quotes never overlap or cross
    chunks. Whitespace-only or fewer-than-four-character final fragments cannot
    form a valid Citation and are omitted. The original evidence is not mutated.
    """
    if not _integer(max_unit_chars, minimum=4) or max_unit_chars > 800:
        raise ValueError("max_unit_chars must be an integer between 4 and 800")
    if not isinstance(evidence, list):
        raise ValueError("evidence must be a list")
    units: list[dict] = []
    scope: str | None = None
    seen_chunks: set[str] = set()
    for source in evidence:
        chunk = source.model_dump() if isinstance(source, Chunk) else source
        if not isinstance(chunk, dict):
            raise ValueError("evidence entries must be chunks")
        for key in ("meeting_id", "chunk_id"):
            if not isinstance(chunk.get(key), str) or not chunk[key].strip():
                raise ValueError(f"evidence requires a nonblank {key}")
        if scope is not None and scope != chunk["meeting_id"]:
            raise ValueError("evidence crosses meeting scope")
        scope = chunk["meeting_id"]
        if chunk["chunk_id"] in seen_chunks:
            raise ValueError("duplicate chunk_id in evidence")
        seen_chunks.add(chunk["chunk_id"])
        text = chunk.get("text")
        if not isinstance(text, str):
            raise ValueError("evidence text must be a string")
        if (not _integer(chunk.get("char_start"))
                or not _integer(chunk.get("char_end"))
                or chunk["char_end"] != chunk["char_start"] + len(text)):
            raise ValueError("evidence character coordinates do not match supplied context")
        line_count = len(text.splitlines())
        if (not _integer(chunk.get("line_start"), minimum=1)
                or not _integer(chunk.get("line_end"), minimum=1)
                or chunk["line_end"] != chunk["line_start"] + max(line_count, 1) - 1):
            raise ValueError("evidence line coordinates do not match supplied context")
        line_break_ends = [match.end() for match in _LINE_BREAK.finditer(text)]
        packed: list[tuple[int, int]] = []
        for start, end in _line_spans(text, max_unit_chars):
            if packed and end - packed[-1][0] <= max_unit_chars:
                packed[-1] = (packed[-1][0], end)
            else:
                packed.append((start, end))
        for start, end in packed:
            quote = text[start:end]
            if len(quote.strip()) < 4:
                continue
            unit = {
                "meeting_id": chunk["meeting_id"], "chunk_id": chunk["chunk_id"],
                "quote": quote, "char_start": chunk["char_start"] + start,
                "char_end": chunk["char_start"] + end,
                "line_start": chunk["line_start"] + bisect_right(line_break_ends, start),
                "line_end": chunk["line_start"] + bisect_left(line_break_ends, end),
            }
            for key in ("workspace_id", "source_revision"):
                if chunk.get(key) is not None:
                    unit[key] = chunk[key]
            metadata = _source_metadata(chunk, unit["char_start"], unit["char_end"])
            if metadata:
                unit["source_metadata"] = metadata
            unit["unit_id"] = _identifier(unit)
            units.append(unit)
    return units


def _unit_registry(units: list[dict]) -> dict[str, dict]:
    if not isinstance(units, list):
        raise ValueError("evidence units must be a list")
    registry: dict[str, dict] = {}
    scope: str | None = None
    authority: tuple | None = None
    for unit in units:
        if not isinstance(unit, dict) or any(key not in unit for key in (*_UNIT_FIELDS, "unit_id")):
            raise ValueError("malformed evidence unit")
        if any(not isinstance(unit[key], str) or not unit[key].strip()
               for key in ("meeting_id", "chunk_id", "unit_id")):
            raise ValueError("evidence unit identifiers must be nonblank strings")
        quote = unit["quote"]
        if not isinstance(quote, str) or len(quote.strip()) < 4 or len(quote) > 800:
            raise ValueError("evidence unit quote is outside citation bounds")
        if (not _integer(unit["char_start"]) or not _integer(unit["char_end"])
                or unit["char_end"] != unit["char_start"] + len(quote)
                or not _integer(unit["line_start"], minimum=1)
                or not _integer(unit["line_end"], minimum=1)
                or unit["line_end"] != unit["line_start"] + len(quote.splitlines()) - 1):
            raise ValueError("evidence unit coordinates do not match its quote")
        if unit["unit_id"] != _identifier(unit):
            raise ValueError("evidence unit content does not match its identifier")
        if scope is not None and unit["meeting_id"] != scope:
            raise ValueError("evidence units cross meeting scope")
        scope = unit["meeting_id"]
        current_authority = (unit.get("workspace_id"), unit.get("source_revision"))
        if authority is not None and current_authority != authority:
            raise ValueError("evidence units cross workspace or source revision")
        authority = current_authority
        if unit["unit_id"] in registry:
            raise ValueError("duplicate evidence unit identifier")
        registry[unit["unit_id"]] = unit
    return registry


def resolve_model_draft(raw: dict, units: list[dict]) -> dict:
    """Replace every claim/action's evidence IDs with separate verbatim citations.

    This is intentionally exact and fail-closed. Unknown, padded, duplicate or
    empty IDs, legacy citation fields, more than five IDs per item and mixed
    meeting registries are errors. Other draft fields are left for the Draft
    schema to validate; neither the input draft nor the registry is modified.
    """
    registry = _unit_registry(units)
    if not isinstance(raw, dict):
        raise ValueError("model draft must be an object")
    resolved = deepcopy(raw)
    for group in ("answer", "actions"):
        items = resolved.get(group, [])
        if not isinstance(items, list):
            raise ValueError(f"{group} must be a list")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError(f"{group} entries must be objects")
            if "citations" in item:
                raise ValueError("model draft must choose evidence_ids, not supply citations")
            if item.get("duplicate_resolution", "unresolved") != "unresolved":
                raise ValueError("model cannot authorize duplicate identity confirmation")
            identifiers = item.pop("evidence_ids", None)
            if not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 5:
                raise ValueError("each claim/action requires one to five evidence_ids")
            if any(not isinstance(identifier, str) or not identifier.strip()
                   or identifier != identifier.strip() for identifier in identifiers):
                raise ValueError("evidence_ids must be exact nonblank strings")
            if len(set(identifiers)) != len(identifiers):
                raise ValueError("duplicate evidence_id in claim/action")
            if any(identifier not in registry for identifier in identifiers):
                raise ValueError("unknown evidence_id outside supplied context")
            for support in item.get("field_support", {}).values():
                field_ids = support.get("supporting_evidence_ids", []) + support.get("contradicting_evidence_ids", [])
                if any(identifier not in registry or identifier not in identifiers for identifier in field_ids):
                    raise ValueError("field evidence_id outside supplied context")
            item["citations"] = [{"chunk_id": registry[identifier]["chunk_id"],
                                  "quote": registry[identifier]["quote"],
                                  **({"evidence_id": identifier,
                                      **{key: registry[identifier][key] for key in (
                                          "meeting_id", "workspace_id", "source_revision", "char_start", "char_end", "line_start", "line_end")
                                         if key in registry[identifier]}}
                                     if registry[identifier].get("source_revision") is not None else {})}
                                 for identifier in identifiers]
    return resolved
