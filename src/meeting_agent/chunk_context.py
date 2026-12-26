"""Bounded, source-only context for dependent retrieval children.

The added text is an index representation, never a replacement for a child's
source text or metadata. Marker-based dependencies are observable heuristics;
they do not resolve pronouns, infer agreement or summarize an antecedent.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from meeting_agent.schemas import Chunk, TranscriptSegment

if TYPE_CHECKING:
    from meeting_agent.chunking import ChunkHierarchy

CONTEXT_POLICY = "source-dependency-context-v1"
_PREFIX = re.compile(
    r"^\s*(?:\[?\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\]?\s*)?"
    r"[^\s:：\[\]。！？.!?][^:：\n\r。！？.!?]{0,59}[:：]\s*"
)
_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:topic|chapter|agenda|议题|章节|主题)"
    r"(?=\s|[:：.、\-\d一二三四五六七八九十])",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[。！？；!?;](?:[\"'”’）)]*)\s*|\.(?=\s|$)\s*|\r?\n")
_ACK = re.compile(
    r"^(?:(?:yes|no|yeah|yep|nope|okay|ok|right|correct|exactly|agreed|sure)"
    r"(?=\s*[,.;!?，。！？、]|\s*$)"
    r"|(?:是的|不是|不行|没错|对的|好的|同意|可以|对|嗯|好)(?=[，。！？、\s]|$))",
    re.IGNORECASE,
)
_DEICTIC = re.compile(
    r"^(?:(?:it|its|this|that|these|those|they|their|them)\b"
    r"|(?:这(?:个|些|种|一|项|笔|是|就|意味着)|那(?:个|些|种|一|项|笔|是)|它|其|上述|该(?:方案|条件|费用|预算|计划)))",
    re.IGNORECASE,
)
_CONJUNCTION = re.compile(
    r"^(?:(?:because|therefore|however|but|so|thus|hence|consequently|also)\b"
    r"|(?:and\s+(?:also|then|that|this))\b|(?:因为|因此|所以|但是|不过|然而|而且|并且|否则|也就是说|更正|纠正))",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"^(?:[\$€£¥￥]?\s*\d|(?:only|about|around|approximately)\s+[\$€£¥￥]?\d|[一二三四五六七八九十百千万两]+(?:元|万|千|百|个|台|天|周|月|年|%))", re.IGNORECASE)


@dataclass(frozen=True)
class ContextSpan:
    """Half-open source interval; role describes why a neighbor was copied."""

    char_start: int
    char_end: int
    role: str

    def as_dict(self) -> dict[str, Any]:
        return {"char_start": self.char_start, "char_end": self.char_end, "role": self.role}


@dataclass(frozen=True)
class ChunkSearchContext:
    search_text: str
    context_spans: tuple[ContextSpan, ...] = ()
    reason: str | None = None
    skipped_reason: str | None = None


@dataclass(frozen=True)
class ParentOverlapProposal:
    """A proposal only: canonical parent intervals and identities do not change."""

    left_span: ContextSpan | None = None
    right_span: ContextSpan | None = None
    reason: str | None = None


def _content(text: str) -> str:
    return _PREFIX.sub("", text, count=1).strip()


def dependency_reason(text: str) -> str | None:
    """Recognize explicit surface markers, without claiming an entailment."""
    content = _content(text)
    if len(content) <= 100 and _ACK.match(content):
        return "short_acknowledgement"
    if len(content) <= 100 and _NUMBER.match(content):
        return "numeric_answer"
    if _DEICTIC.match(content):
        return "deictic_opening"
    if _CONJUNCTION.match(content):
        return "connective_opening"
    return None


def _sentences(transcript: str, start: int, end: int) -> list[tuple[int, int]]:
    cursor = start
    spans = []
    for match in _SENTENCE_END.finditer(transcript, start, end):
        stop = match.end()
        if _content(transcript[cursor:stop]) and not _HEADING.match(transcript[cursor:stop]):
            spans.append((cursor, stop))
        cursor = stop
    if cursor < end and _content(transcript[cursor:end]) and not _HEADING.match(transcript[cursor:end]):
        spans.append((cursor, end))
    return spans


def _topic_floor(parent: Chunk, transcript: str, position: int) -> int:
    """Defend against callers passing an overlapping/mixed-topic parent."""
    floor = parent.char_start
    previous_topic = None
    for segment in parent.segments:
        if segment.char_start > position:
            break
        if segment.topic != previous_topic:
            floor = max(floor, segment.char_start)
        previous_topic = segment.topic
    offset = parent.char_start
    for line in transcript[parent.char_start:position].splitlines(keepends=True):
        if _HEADING.match(line):
            floor = offset + len(line)
        offset += len(line)
    return floor


def _is_question(text: str) -> bool:
    return _content(text).rstrip('"\'”’）) \r\n').endswith(("?", "？"))


def _select_previous(
    transcript: str, start: int, end: int, dependent_text: str, max_chars: int,
) -> tuple[tuple[ContextSpan, ...], str | None, str | None]:
    reason = dependency_reason(dependent_text)
    if reason is None:
        return (), None, None
    spans = _sentences(transcript, start, end)
    if not spans:
        return (), reason, "no_previous_source_in_topic"
    left, right = spans[-1]
    previous = transcript[left:right]
    if reason == "numeric_answer" and not _is_question(previous):
        return (), reason, "numeric_fragment_without_adjacent_question"
    # Never trim a condition or a question to fit the context budget.
    if right - left > max_chars:
        return (), reason, "complete_antecedent_exceeds_budget"
    role = "question" if _is_question(previous) else "antecedent"
    selected = [ContextSpan(left, right, role)]
    # A previous dependent clause can itself need its immediately preceding
    # sentence. Limit this to one hop; retain a complete source sentence or stop.
    if dependency_reason(previous) and len(spans) >= 2:
        earlier_left, earlier_right = spans[-2]
        if right - left + earlier_right - earlier_left <= max_chars:
            selected.insert(0, ContextSpan(earlier_left, earlier_right, "antecedent"))
    return tuple(selected), reason, None


def build_child_search_text(
    child: Chunk, parent: Chunk, transcript: str, *, max_context_chars: int = 400,
) -> ChunkSearchContext:
    """Copy complete prior source sentences inside the child's canonical topic.

    The source body must occur verbatim in the result. Added source characters
    have a separate budget and provenance. Short acknowledgements are retained;
    neighbors are never assigned the child's speaker, time or exact filters.
    """
    if type(max_context_chars) is not int or max_context_chars < 0:
        raise ValueError("max_context_chars must be a nonnegative integer")
    if not 0 <= parent.char_start <= child.char_start < child.char_end <= parent.char_end <= len(transcript):
        raise ValueError("child must lie wholly inside its canonical parent")
    if child.text != transcript[child.char_start:child.char_end]:
        raise ValueError("child text must equal its authoritative source span")
    if parent.text != transcript[parent.char_start:parent.char_end]:
        raise ValueError("parent text must equal its authoritative source span")
    if max_context_chars == 0:
        return ChunkSearchContext(child.text, skipped_reason="disabled_by_budget")
    floor = _topic_floor(parent, transcript, child.char_start)
    spans, reason, skipped = _select_previous(
        transcript, floor, child.char_start, child.text, max_context_chars,
    )
    if not spans:
        return ChunkSearchContext(child.text, reason=reason, skipped_reason=skipped)
    return ChunkSearchContext(render_child_search_text(child, transcript, spans), spans, reason)


def render_child_search_text(
    child: Chunk, transcript: str, spans: Iterable[ContextSpan],
) -> str:
    """Render auditable source snippets; also used to validate index payloads."""
    if (not 0 <= child.char_start < child.char_end <= len(transcript)
            or child.text != transcript[child.char_start:child.char_end]):
        raise ValueError("child text must equal its authoritative source span")
    spans = tuple(spans)
    previous_end = 0
    for span in spans:
        if (type(span.char_start) is not int or type(span.char_end) is not int
                or not previous_end <= span.char_start < span.char_end <= child.char_start
                or span.role not in {"antecedent", "question", "previous_clause"}):
            raise ValueError("index context must be ordered, nonoverlapping preceding source spans")
        previous_end = span.char_end
    if not spans:
        return child.text
    blocks = []
    for span in spans:
        # Each context label is separate from the current speaker label. Text
        # without a speaker prefix remains an unattributed source excerpt.
        blocks.append(f"Context (source chars {span.char_start}:{span.char_end}; {span.role}):\n"
                      + transcript[span.char_start:span.char_end])
    label = "Current utterance"
    if child.speaker and not _PREFIX.match(child.text):
        label += f" (speaker metadata: {child.speaker})"
    blocks.append(label + ":\n" + child.text)
    return "\n".join(blocks)


def enrich_child_context(
    hierarchy: ChunkHierarchy, *, max_context_chars: int = 400,
) -> tuple[ChunkHierarchy, dict[str, Any]]:
    """Return a copy with index context, keeping source identity/metadata intact.

    Call with canonical, non-overlapping topic parents. Children not wholly
    contained in their mapped parent are skipped and counted, never cropped.
    """
    if type(max_context_chars) is not int or max_context_chars < 0:
        raise ValueError("max_context_chars must be a nonnegative integer")
    if hierarchy.config.parent_strategy != "topic":
        diagnostics = {"policy": CONTEXT_POLICY, "enriched_children": 0,
                       "added_source_characters": 0, "max_context_chars": max_context_chars,
                       "dependency_reasons": {},
                       "skipped_reasons": {"requires_canonical_topic_parents": len(hierarchy.children)}}
        return replace(hierarchy, diagnostics={**hierarchy.diagnostics, "child_context": diagnostics}), diagnostics
    parents = {parent.chunk_id: parent for parent in hierarchy.parents}
    children = []
    reasons: Counter[str] = Counter()
    skipped: Counter[str] = Counter()
    source_chars = enriched = 0
    for child in hierarchy.children:
        parent = parents.get(child.parent_id)
        if parent is None or not parent.char_start <= child.char_start < child.char_end <= parent.char_end:
            children.append(child)
            skipped["missing_containing_canonical_parent"] += 1
            continue
        context = build_child_search_text(child, parent, hierarchy.transcript, max_context_chars=max_context_chars)
        updates = {
            "search_text": context.search_text if context.context_spans else None,
            "search_context_spans": [span.as_dict() for span in context.context_spans],
            "search_context_reason": context.reason if context.context_spans else None,
        }
        # Validation (rather than model_copy of raw dicts) materializes the
        # shared provenance schema and rejects unrecognized storage fields.
        children.append(type(child).model_validate({**child.model_dump(), **updates}))
        if context.context_spans:
            enriched += 1
            source_chars += sum(span.char_end - span.char_start for span in context.context_spans)
            reasons[context.reason] += 1
        if context.skipped_reason:
            skipped[context.skipped_reason] += 1
    diagnostics = {"policy": CONTEXT_POLICY, "enriched_children": enriched,
                   "added_source_characters": source_chars, "max_context_chars": max_context_chars,
                   "dependency_reasons": dict(reasons), "skipped_reasons": dict(skipped)}
    return replace(hierarchy, children=children,
                   diagnostics={**hierarchy.diagnostics, "child_context": diagnostics}), diagnostics


def choose_parent_overlap(
    parent: Chunk, all_parents: list[Chunk], source_units: list[TranscriptSegment],
    transcript: str, *, max_context_chars: int = 400,
    explicit_boundaries: tuple[int, ...] = (),
) -> ParentOverlapProposal:
    """Propose one-sided context only for a visible dependency across an edge.

    Unlike fixed N-turn overlap this leaves independent edges alone. Explicit
    topic changes (including repeated headings) block it. This helper does not
    mutate canonical parents or child mappings; the caller can extend a return
    view using its returned source span while retaining canonical provenance.
    """
    if type(max_context_chars) is not int or max_context_chars < 0:
        raise ValueError("max_context_chars must be a nonnegative integer")
    if max_context_chars == 0:
        return ParentOverlapProposal()
    before = next((item for item in all_parents if item.char_end == parent.char_start), None)
    after = next((item for item in all_parents if item.char_start == parent.char_end), None)
    blockers = set(explicit_boundaries)
    for left, right in zip(source_units, source_units[1:], strict=False):
        if left.topic != right.topic:
            blockers.add(right.char_start)
    offset = 0
    for line in transcript.splitlines(keepends=True):
        if _HEADING.match(line):
            blockers.add(offset)
        offset += len(line)

    def compatible(left: Chunk, right: Chunk) -> bool:
        return (left.meeting_id == right.meeting_id
                and not any(left.char_start < point <= right.char_start for point in blockers)
                and not (left.topic != right.topic and (left.topic is not None or right.topic is not None)))

    current_sentences = _sentences(transcript, parent.char_start, parent.char_end)
    if before and current_sentences and compatible(before, parent):
        first_start, first_end = current_sentences[0]
        spans, reason, _ = _select_previous(
            transcript, before.char_start, before.char_end,
            transcript[first_start:first_end], max_context_chars,
        )
        if spans:
            if spans[-1].char_end - spans[0].char_start > max_context_chars:
                spans = spans[-1:]
            return ParentOverlapProposal(
                left_span=ContextSpan(spans[0].char_start, spans[-1].char_end, spans[-1].role),
                reason=reason,
            )
    if after and compatible(parent, after):
        previous = current_sentences
        following = _sentences(transcript, after.char_start, after.char_end)
        if previous and following and _is_question(transcript[previous[-1][0]:previous[-1][1]]):
            left, right = following[0]
            reason = dependency_reason(transcript[left:right])
            if reason in {"short_acknowledgement", "numeric_answer", "deictic_opening"} and right - left <= max_context_chars:
                return ParentOverlapProposal(right_span=ContextSpan(left, right, "reply"), reason="adjacent_question_reply")
    return ParentOverlapProposal()
