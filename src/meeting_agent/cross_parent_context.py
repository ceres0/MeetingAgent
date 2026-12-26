"""Bounded source context for model scoring, without modifying source chunks.

The two modes differ only in whether inferred parent edges are hard fences.
Explicit source topic transitions (including transitions back to a past label),
heading instances and observed pauses of at least 60 seconds remain fences.
The pause guard requires an actual preceding end and following start time; start
spacing is not silence, and missing times are reported rather than invented.
Surface dependency markers select context, not an inferred discourse relation.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from meeting_agent.chunk_context import (
    _HEADING,
    ContextSpan,
    _content,
    _is_question,
    dependency_reason,
    render_child_search_text,
)
from meeting_agent.chunking import (
    ChunkHierarchy,
    _aggregate,
    _clip_segments,
    _merge_segments,
    _structure,
)
from meeting_agent.schemas import Chunk, TranscriptSegment

CONTEXT_POLICY = "bounded-cross-parent-source-context-v1"
MAX_CONTEXT_CHARS = 400
OBSERVED_GAP_SECONDS = 60.0
_FILLER = re.compile(r"^(?:well|um|uh|erm|er|okay|ok)\b[\s,.;:!?，。！？、-]*", re.IGNORECASE)
# Explicit discourse transitions/closures are self-contained control speech,
# even when they begin with "so", "however" or "that said".
_TOPIC_TRANSITION = re.compile(
    r"\b(?:mov(?:e|ing) on|turn(?:ing)? to|switch(?:ing)? to|return(?:ing)? to|"
    r"next (?:agenda )?(?:topic|item|point|question)|"
    r"let['’]?s (?:start|begin|move|turn|discuss)|"
    r"(?:end|close|wrap up|adjourn).{0,32}(?:meeting|discussion|session)|"
    r"(?:first|next|now).{0,24}(?:discuss|review|present|talk about))\b|"
    r"(?:下一个(?:议题|问题)|接下来(?:讨论|看|讲)|转到|回到.{0,12}(?:议题|问题)|"
    r"开始讨论|结束(?:会议|讨论)|会议结束)", re.IGNORECASE,
)
_ACK_TOKENS = frozenset({
    "yes", "no", "yeah", "yep", "yup", "nope", "okay", "ok", "right",
    "correct", "exactly", "agreed", "sure", "alright", "mm", "hmm", "mhm",
    "hm", "uh", "huh", "um", "erm", "er", "是的", "不是", "没错", "对的",
    "好的", "同意", "可以", "对", "嗯", "好", "哦", "啊",
})
_ACK_PHRASE = re.compile(r"\b(?:that(?:[’']s| is) (?:right|correct)|i agree|i see|of course)\b", re.IGNORECASE)
_WORD = re.compile(r"[a-z]+|[\u3400-\u9fff]+", re.IGNORECASE)
# A newline ends a source utterance even in transcripts lacking punctuation.
_SENTENCE_END = re.compile(r"[。！？；!?;](?:[\"'”’）)]*)[ \t]*|\.(?=\s|$)[ \t]*|\r\n|[\r\n\u2028\u2029]")


def _pure_ack(text: str) -> bool:
    body = _ACK_PHRASE.sub("right", _content(text))
    tokens = _WORD.findall(body.lower())
    residue = _WORD.sub("", body)
    return bool(tokens) and all(token in _ACK_TOKENS for token in tokens) and not any(char.isalnum() for char in residue)


def _reason(text: str) -> str | None:
    if _pure_ack(text):
        return "pure_acknowledgement"
    body = _content(text)
    for _ in range(4):
        stripped = _FILLER.sub("", body, count=1)
        if stripped == body:
            break
        body = stripped
    reason = dependency_reason(body)
    # Existing short_acknowledgement is a prefix heuristic. A substantive
    # "Yes, the product ships Friday" is not enough to infer dependency.
    return None if reason == "short_acknowledgement" else reason


def _validate_partition(chunks: list[Chunk], transcript: str, meeting_id: str, kind: str) -> None:
    cursor, identifiers = 0, set()
    for chunk in chunks:
        if (chunk.chunk_id in identifiers or chunk.meeting_id != meeting_id
                or chunk.char_start != cursor or not cursor < chunk.char_end <= len(transcript)
                or chunk.text != transcript[cursor:chunk.char_end]):
            raise ValueError(f"{kind} must be an ordered, complete authoritative source partition in one meeting")
        identifiers.add(chunk.chunk_id)
        cursor = chunk.char_end
        segment_end = chunk.char_start
        for segment in chunk.segments:
            if not segment_end <= segment.char_start < segment.char_end <= chunk.char_end:
                raise ValueError(f"{kind} source metadata must be ordered and contained")
            segment_end = segment.char_end
        if chunk.segments:
            expected = _aggregate(chunk.segments)
            for key in ("speaker", "speakers", "timestamp_start", "timestamp_end", "topic"):
                if getattr(chunk, key) != expected[key]:
                    raise ValueError(f"{kind} aggregate metadata differs from source segments: {key}")
    if cursor != len(transcript):
        raise ValueError(f"{kind} must cover the complete source")


def _validate(hierarchy: ChunkHierarchy) -> list[TranscriptSegment]:
    if hierarchy.config.parent_strategy != "topic":
        raise ValueError("source context requires canonical topic parents")
    chunks = hierarchy.children + hierarchy.parents
    meeting_id = chunks[0].meeting_id if chunks else ""
    _validate_partition(hierarchy.parents, hierarchy.transcript, meeting_id, "parents")
    _validate_partition(hierarchy.children, hierarchy.transcript, meeting_id, "children")
    parents = {parent.chunk_id: parent for parent in hierarchy.parents}
    annotations = _merge_segments([segment for parent in hierarchy.parents for segment in parent.segments])
    for child in hierarchy.children:
        parent = parents.get(child.parent_id)
        if parent is None or not parent.char_start <= child.char_start < child.char_end <= parent.char_end:
            raise ValueError("each child must map to its containing authoritative parent")
        expected = _merge_segments(_clip_segments(annotations, child.char_start, child.char_end))
        if _merge_segments(child.segments) != expected:
            raise ValueError("child and parent source metadata disagree")
        # When source annotations are absent, top-level source metadata must
        # agree where both sides assert it; missing values remain unknown.
        if not annotations:
            for key in ("speaker", "topic"):
                left, right = getattr(child, key), getattr(parent, key)
                if left is not None and right is not None and left != right:
                    raise ValueError(f"child and parent unsegmented metadata disagree: {key}")
    # Prefix/heading parsing uses only the authoritative source plus supplied
    # source annotations, never inferred macro labels or a question.
    _, source_segments = _structure(hierarchy.transcript, annotations)
    # Fallback top-level topic labels cannot be ignored when no segment
    # annotation exists. Use them as conservative fences, not invented text.
    if not annotations:
        asserted = [TranscriptSegment(char_start=c.char_start, char_end=c.char_end,
                    topic=c.topic or parents[c.parent_id].topic, speaker=c.speaker, timestamp_start=c.timestamp_start,
                    timestamp_end=c.timestamp_end)
                    for c in hierarchy.children if any(value is not None for value in
                    (c.topic, parents[c.parent_id].topic, c.speaker, c.timestamp_start, c.timestamp_end))]
        if asserted:
            _, source_segments = _structure(hierarchy.transcript, asserted)
    return source_segments


def _units(transcript: str) -> list[tuple[int, int]]:
    """Whole source sentences/utterances, retaining whitespace in their spans."""
    result, start = [], 0
    for match in _SENTENCE_END.finditer(transcript):
        end = match.end()
        # Absorb empty newline/whitespace tails into the preceding unit, so an
        # ACK chain is represented by complete contiguous original intervals.
        if not _content(transcript[start:end]):
            if result:
                result[-1] = (result[-1][0], end)
        else:
            result.append((start, end))
        start = end
    if start < len(transcript) and _content(transcript[start:]):
        result.append((start, len(transcript)))
    return result


def _fences(transcript: str, segments: list[TranscriptSegment]) -> tuple[list[tuple[int, str]], int]:
    edges: list[tuple[int, str]] = [(0, "source_start")]
    observed_gaps = 0
    for left, right in zip(segments, segments[1:], strict=False):
        if left.topic != right.topic:
            edges.append((right.char_start, "explicit_source_topic"))
        if (left.timestamp_end is not None and right.timestamp_start is not None
                and right.timestamp_start - left.timestamp_end >= OBSERVED_GAP_SECONDS):
            edges.append((right.char_start, "observed_time_gap"))
            observed_gaps += 1
    offset = 0
    for line in transcript.splitlines(keepends=True):
        if _HEADING.match(line):
            edges.append((offset, "source_heading"))
            edges.append((offset + len(line), "source_heading"))
        offset += len(line)
    return sorted(set(edges)), observed_gaps


def build_model_contexts(
    hierarchy: ChunkHierarchy, *, allow_cross_parent: bool, max_context_chars: int = 400,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Build source-context model inputs without changing a hierarchy or index.

    A dependent child gets the closest substantive sentence plus any intervening
    pure ACK/backchannel units, only if that entire source chain fits the budget.
    There is no recursive dependency traversal. ACK-only and numeric children
    require an immediately adjacent explicit question. An unfinished source unit
    before a child is never silently cropped into a purported antecedent.
    """
    if type(allow_cross_parent) is not bool:
        raise ValueError("allow_cross_parent must be boolean")
    if type(max_context_chars) is not int or not 0 <= max_context_chars <= MAX_CONTEXT_CHARS:
        raise ValueError("max_context_chars must be an integer between 0 and 400")
    segments = _validate(hierarchy)
    transcript = hierarchy.transcript
    units = _units(transcript)
    fences, observed_gaps = _fences(transcript, segments)
    parents = {parent.chunk_id: parent for parent in hierarchy.parents}
    reasons: Counter[str] = Counter()
    skips: Counter[str] = Counter()
    contexts: dict[str, dict[str, Any]] = {}
    for child in hierarchy.children:
        parent = parents[child.parent_id]
        reason = _reason(child.text)
        spans: list[ContextSpan] = []
        skip = None
        floor, floor_reason = max((edge for edge in fences if edge[0] <= child.char_start), key=lambda item: item[0])
        if not allow_cross_parent and parent.char_start > floor:
            floor, floor_reason = parent.char_start, "parent_boundary"
        # Children straddling a source fence are not allowed to smuggle context
        # into another source topic, even if the input parent is overly broad.
        inside_fence = any(child.char_start < position < child.char_end for position, _ in fences)
        previous = [(start, end) for start, end in units if end <= child.char_start]
        if max_context_chars == 0:
            skip = "disabled_by_budget"
        elif _TOPIC_TRANSITION.search(_content(child.text)[:160]):
            skip = "self_contained_topic_transition"
        elif reason is None:
            skip = "no_explicit_dependency_marker"
        elif inside_fence:
            skip = "child_crosses_source_fence"
        elif previous and previous[-1][1] != child.char_start:
            skip = "incomplete_adjacent_source_unit"
        elif not previous or previous[-1][0] < floor:
            skip = "no_complete_previous_source_in_scope"
        else:
            chain: list[tuple[int, int]] = []
            for start, end in reversed(previous):
                if start < floor:
                    skip = "source_fence_before_substantive_antecedent"
                    break
                # Bound by source distance rather than a fixed number of hops.
                if child.char_start - start > max_context_chars:
                    skip = "complete_antecedent_chain_exceeds_budget"
                    break
                body = transcript[start:end]
                if _HEADING.match(body):
                    skip = "source_heading_before_substantive_antecedent"
                    break
                if reason in {"pure_acknowledgement", "numeric_answer"}:
                    if not _is_question(body):
                        skip = "answer_without_adjacent_explicit_question"
                    else:
                        spans = [ContextSpan(start, end, "question")]
                    break
                chain.append((start, end))
                if not _pure_ack(body):
                    chain.reverse()
                    spans = [ContextSpan(left, right, "question" if index == 0 and _is_question(transcript[left:right])
                                         else "antecedent" if index == 0 else "previous_clause")
                             for index, (left, right) in enumerate(chain)]
                    break
            if not spans and skip is None:
                skip = "no_substantive_antecedent"
        if reason:
            reasons[reason] += 1
        if skip:
            skips[skip] += 1
        source_chars = sum(span.char_end - span.char_start for span in spans)
        used_segments = [segment for segment in segments
                         if spans and segment.char_start < child.char_end and segment.char_end > spans[0].char_start]
        timestamp_status = ("observed_end_and_start_available"
                            if len(used_segments) >= 2 and all(left.timestamp_end is not None and right.timestamp_start is not None
                              for left, right in zip(used_segments, used_segments[1:], strict=False))
                            else "unknown_no_silence_inferred")
        contexts[child.chunk_id] = {
            "text": render_child_search_text(child, transcript, spans),
            "source_spans": [span.as_dict() for span in spans],
            "reason": reason, "skipped_reason": skip,
            "added_source_chars": source_chars,
            "crossed_parent_boundary": bool(spans and spans[0].char_start < parent.char_start),
            "scope_floor": floor, "scope_floor_reason": floor_reason,
            "timestamp_status": timestamp_status,
        }
    diagnostics = {
        "policy": CONTEXT_POLICY, "allow_cross_parent": allow_cross_parent,
        "max_context_chars": max_context_chars, "observed_gap_seconds": OBSERVED_GAP_SECONDS,
        "source_fence_count": len(fences), "observed_time_gap_count": observed_gaps,
        "child_count": len(contexts),
        "enriched_children": sum(bool(row["source_spans"]) for row in contexts.values()),
        "crossed_parent_children": sum(row["crossed_parent_boundary"] for row in contexts.values()),
        "added_source_characters": sum(row["added_source_chars"] for row in contexts.values()),
        "dependency_reasons": dict(reasons), "skipped_reasons": dict(skips),
        "time_policy": "Only observed prior end and subsequent start support a gap; missing times remain unknown.",
        "dependency_policy": "Surface cue plus nearest substantive source unit and intervening pure ACKs; no relation inference or recursive traversal.",
    }
    return contexts, diagnostics
