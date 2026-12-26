"""Lossless two-level transcript chunks with independently configurable boundaries.

Children always partition the source; changing the return strategy never changes
their text, identity or search metadata. Topic parents also partition the source
unless optional turn overlap is enabled. Window parents deliberately overlap.
Lexical cosine is an inspectable heuristic, not a semantic embedding model.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from meeting_agent.schemas import Chunk, TranscriptSegment
from meeting_agent.topic_boundaries import protect_dialogue_boundaries

CHUNKING_VERSION = "topic-hierarchy-v2"
_TIMESTAMP = r"\[?(?P<time>\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\]?"
_PREFIX = re.compile(
    rf"^\s*(?:{_TIMESTAMP}\s*)?(?P<speaker>[^\s:：\[\]。！？.!?]"
    r"[^:：\n\r。！？.!?]{0,59})\s*[:：]\s*"
)
_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:topic|chapter|agenda|议题|章节|主题)"
    r"(?=\s|[:：.、\-\d一二三四五六七八九十])"
    r"(?:\s*(?:\d+|[一二三四五六七八九十]+))?\s*[:：.、\-]?\s*(?P<topic>.+?)\s*$",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[。！？；!?;](?:[\"'”’）)]*)\s*|\.(?=\s|$)\s*|\r?\n")
_LINE_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_WORDS = re.compile(r"[a-zA-Z0-9]+(?:[_'-][a-zA-Z0-9]+)*|[\u3400-\u9fff\uf900-\ufaff]+")
_STOPWORDS = frozenset({"a", "an", "and", "are", "at", "by", "for", "in", "is", "of", "on", "or", "the", "to", "was", "we", "it", "this", "that"})


@dataclass(frozen=True)
class ChunkingConfig:
    child_strategy: str = "semantic"
    parent_strategy: str = "topic"
    semantic_backend: str = "lexical"
    max_child_chars: int = 900
    max_parent_chars: int = 6000
    window_radius: int = 1
    similarity_threshold: float = 0.55
    min_semantic_chars: int = 80
    overlap_turns: int = 0
    protect_dialogue_pairs: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.protect_dialogue_pairs, bool):
            raise ValueError("protect_dialogue_pairs must be boolean")
        for field, choices in (
            ("child_strategy", {"turn", "semantic"}),
            ("parent_strategy", {"flat", "window", "topic"}),
            ("semantic_backend", {"lexical", "embedding"}),
        ):
            if getattr(self, field) not in choices:
                raise ValueError(f"{field} must be one of {sorted(choices)}")
        for field in ("max_child_chars", "max_parent_chars", "min_semantic_chars"):
            if type(getattr(self, field)) is not int or getattr(self, field) < 1:
                raise ValueError(f"{field} must be a positive integer")
        for field in ("window_radius", "overlap_turns"):
            if type(getattr(self, field)) is not int or getattr(self, field) < 0:
                raise ValueError(f"{field} must be a nonnegative integer")
        value = self.similarity_threshold
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not -1 <= value <= 1:
            raise ValueError("similarity_threshold must be finite and between -1 and 1")


@dataclass
class ChunkHierarchy:
    children: list[Chunk]
    parents: list[Chunk]
    diagnostics: dict[str, Any]
    transcript: str
    config: ChunkingConfig


DEFAULT_CONFIG = ChunkingConfig()


@dataclass
class _Turn:
    start: int
    end: int
    speaker: str | None
    topic: str | None
    region: int


def _metadata(segment: TranscriptSegment) -> tuple:
    return (segment.speaker, segment.timestamp_start, segment.timestamp_end, segment.topic)


def _merge_segments(segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    merged: list[TranscriptSegment] = []
    for segment in segments:
        if merged and merged[-1].char_end == segment.char_start and _metadata(merged[-1]) == _metadata(segment):
            merged[-1] = merged[-1].model_copy(update={"char_end": segment.char_end})
        else:
            merged.append(segment)
    return merged


def _seconds(value: str) -> float:
    fields = [float(field) for field in value.split(":")]
    if any(field >= 60 for field in fields[1:]):
        raise ValueError("invalid transcript timestamp")
    return sum(field * (60 ** index) for index, field in enumerate(reversed(fields)))


def _structure(transcript: str, annotations: list[TranscriptSegment]) -> tuple[list[_Turn], list[TranscriptSegment]]:
    previous = 0
    for annotation in annotations:
        if annotation.char_start < previous or annotation.char_end > len(transcript):
            raise ValueError("segments must be ordered, non-overlapping and within transcript")
        previous = annotation.char_end
    turns: list[_Turn] = []
    segments: list[TranscriptSegment] = []
    speaker = topic = previous_topic = None
    timestamp_start = timestamp_end = None
    offset = region = annotation_index = 0
    paragraph_break = False
    for line in transcript.splitlines(keepends=True):
        line_end = offset + len(line)
        heading = _HEADING.match(line.strip())
        prefix = None if heading else _PREFIX.match(line)
        force_turn = bool(heading) or (paragraph_break and speaker is None)
        if heading:
            topic = heading.group("topic").strip()
            speaker = timestamp_start = timestamp_end = None
        elif prefix:
            speaker = prefix.group("speaker").strip()
            # A fresh explicit prefix without a timestamp gives no new time.
            timestamp_start = timestamp_end = None
            if prefix.group("time"):
                timestamp_start = _seconds(prefix.group("time"))
        cuts = {offset, line_end}
        scan = annotation_index
        while scan < len(annotations) and annotations[scan].char_start < line_end:
            annotation = annotations[scan]
            if annotation.char_end > offset:
                cuts.update({max(offset, annotation.char_start), min(line_end, annotation.char_end)})
            scan += 1
        points = sorted(cuts)
        for start, end in zip(points, points[1:], strict=False):
            while annotation_index < len(annotations) and annotations[annotation_index].char_end <= start:
                annotation_index += 1
            annotation = annotations[annotation_index] if annotation_index < len(annotations) else None
            effective_speaker, effective_topic = speaker, topic
            effective_start, effective_end = timestamp_start, timestamp_end
            if annotation is not None and annotation.char_start <= start < annotation.char_end:
                if annotation.speaker is not None:
                    effective_speaker = annotation.speaker
                if annotation.timestamp_start is not None:
                    effective_start = annotation.timestamp_start
                    effective_end = annotation.timestamp_end
                if annotation.timestamp_end is not None:
                    effective_end = annotation.timestamp_end
                if annotation.topic is not None:
                    effective_topic = annotation.topic
            if effective_topic != previous_topic or (heading and start == offset):
                region += 1
                force_turn = True
            previous_topic = effective_topic
            segment = TranscriptSegment(char_start=start, char_end=end, speaker=effective_speaker,
                                        timestamp_start=effective_start, timestamp_end=effective_end,
                                        topic=effective_topic)
            segments.append(segment)
            if turns and not force_turn and turns[-1].speaker == effective_speaker and turns[-1].region == region:
                turns[-1].end = end
            else:
                turns.append(_Turn(start, end, effective_speaker, effective_topic, region))
            force_turn = False
        paragraph_break = not line.strip()
        offset = line_end
    return turns, _merge_segments(segments)


def _sentence_spans(transcript: str, start: int, end: int) -> list[tuple[int, int]]:
    cursor = start
    spans = []
    for match in _SENTENCE_END.finditer(transcript, start, end):
        stop = match.end()
        if stop > cursor:
            spans.append((cursor, stop))
            cursor = stop
    if cursor < end:
        spans.append((cursor, end))
    return spans


def _content(text: str) -> str:
    return " ".join(_PREFIX.sub("", line).strip() for line in text.splitlines() if not _HEADING.match(line))


def _tokens(text: str) -> Counter[str]:
    result: Counter[str] = Counter()
    for match in _WORDS.finditer(text.lower()):
        word = match.group()
        if word in _STOPWORDS:
            continue
        if "\u3400" <= word[0] <= "\ufaff":
            result.update([word] if len(word) == 1 else [word[index:index + 2] for index in range(len(word) - 1)])
        else:
            result[word] += 1
    return result


class _Similarity:
    def __init__(self, config: ChunkingConfig, embedder: Any):
        self.config = config
        self.embedder = embedder
        self.vectors: dict[str, Any] = {}
        if config.semantic_backend == "embedding" and embedder is None:
            raise ValueError("embedding semantic_backend requires an embedder; no lexical fallback is used")

    def score(self, pairs: list[tuple[str, str]]) -> list[float]:
        missing = list(dict.fromkeys(text for pair in pairs for text in pair if text not in self.vectors))
        if self.config.semantic_backend == "lexical":
            self.vectors.update((text, _tokens(text)) for text in missing)
        elif missing:
            method = getattr(self.embedder, "embed", None) or getattr(self.embedder, "embed_documents", None)
            if method is None:
                raise ValueError("embedder must implement embed(texts) or embed_documents(texts)")
            vectors = method(missing)
            if len(vectors) != len(missing):
                raise ValueError("embedding result count does not match input")
            dimension = len(next(iter(self.vectors.values()))) if self.vectors else None
            for text, vector in zip(missing, vectors, strict=True):
                if not vector or (dimension is not None and len(vector) != dimension):
                    raise ValueError("embedding vectors must have a consistent nonzero dimension")
                if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in vector):
                    raise ValueError("embedding vectors must be finite numbers")
                if not any(vector):
                    raise ValueError("embedding vectors must have a nonzero norm")
                dimension = len(vector)
                self.vectors[text] = vector
        scores = []
        for first, second in pairs:
            left, right = self.vectors[first], self.vectors[second]
            if self.config.semantic_backend == "lexical":
                dot = sum(value * right.get(key, 0) for key, value in left.items())
                norm = math.sqrt(sum(value * value for value in left.values()) * sum(value * value for value in right.values()))
            else:
                dot = sum(x * y for x, y in zip(left, right, strict=True))
                norm = math.sqrt(sum(value * value for value in left) * sum(value * value for value in right))
            scores.append(dot / norm if norm else 1.0)
        return scores


def _semantic_cuts(transcript: str, spans: list[tuple[int, int]], config: ChunkingConfig,
                   similarity: _Similarity) -> list[int]:
    """Compare neighboring context windows, suppressing short backchannel cuts."""
    if len(spans) < 2:
        return []
    contents = [_content(transcript[start:end]) for start, end in spans]
    candidates: list[int] = []
    pairs: list[tuple[str, str]] = []
    short = min(32, max(1, config.min_semantic_chars // 2))
    for index in range(1, len(spans)):
        # A brief acknowledgement stays attached to the preceding discussion.
        if len(contents[index].strip()) < short:
            continue
        left: list[str] = []
        right: list[str] = []
        for candidate in reversed(contents[max(0, index - 3):index]):
            left.insert(0, candidate)
            if sum(map(len, left)) >= config.min_semantic_chars:
                break
        for candidate in contents[index:index + 3]:
            right.append(candidate)
            if sum(map(len, right)) >= config.min_semantic_chars:
                break
        if not any(left) or not any(right):
            continue
        candidates.append(spans[index][0])
        pairs.append((" ".join(left), " ".join(right)))
    cuts = []
    previous = spans[0][0]
    end = spans[-1][1]
    for point, score in zip(candidates, similarity.score(pairs), strict=True):
        if point - previous < config.min_semantic_chars or end - point < config.min_semantic_chars:
            continue
        if score < config.similarity_threshold:
            cuts.append(point)
            previous = point
    return cuts


def _bounded_spans(transcript: str, start: int, end: int, maximum: int) -> list[tuple[int, int]]:
    """Honor a safety cap, preferring sentence boundaries in the latter half."""
    boundaries = [stop for _, stop in _sentence_spans(transcript, start, end)]
    spans = []
    while end - start > maximum:
        available = [point for point in boundaries if start < point and start + maximum // 2 <= point <= start + maximum]
        stop = available[-1] if available else start + maximum
        spans.append((start, stop))
        start = stop
    if start < end:
        spans.append((start, end))
    return spans


def _clip_segments(segments: list[TranscriptSegment], start: int, end: int) -> list[TranscriptSegment]:
    return [segment.model_copy(update={"char_start": max(start, segment.char_start),
                                      "char_end": min(end, segment.char_end)})
            for segment in segments if segment.char_start < end and segment.char_end > start]


def _aggregate(segments: list[TranscriptSegment]) -> dict[str, Any]:
    speakers = list(dict.fromkeys(segment.speaker for segment in segments if segment.speaker))
    topics = list(dict.fromkeys(segment.topic for segment in segments if segment.topic))
    starts = [segment.timestamp_start for segment in segments if segment.timestamp_start is not None]
    ends = [segment.timestamp_end for segment in segments if segment.timestamp_end is not None]
    return {"speaker": speakers[0] if len(speakers) == 1 else None, "speakers": speakers,
            "timestamp_start": min(starts) if starts else None,
            "timestamp_end": max(ends) if ends else None,
            "topic": topics[0] if len(topics) == 1 else None, "segments": segments}


def _identifier(meeting_id: str, start: int, end: int, kind: str) -> str:
    digest = hashlib.sha256(f"{CHUNKING_VERSION}:{meeting_id}:{start}:{end}:{kind}".encode()).hexdigest()[:24]
    return f"{kind}_{digest}"


def _line_number(text: str, position: int) -> int:
    return 1 + sum(match.end() <= position for match in _LINE_BREAK.finditer(text))


def _chunk(meeting_id: str, transcript: str, start: int, end: int, ordinal: int,
           segments: list[TranscriptSegment], kind: str) -> Chunk:
    text = transcript[start:end]
    return Chunk(chunk_id=_identifier(meeting_id, start, end, kind), meeting_id=meeting_id,
                 ordinal=ordinal, text=text, char_start=start, char_end=end,
                 line_start=_line_number(transcript, start),
                 line_end=_line_number(transcript, end - 1),
                 chunking_version=CHUNKING_VERSION, **_aggregate(_clip_segments(segments, start, end)))


def slice_chunk(chunk: Chunk, start: int, end: int) -> Chunk:
    """Crop by absolute source offsets, retaining only overlapping annotations."""
    if not chunk.char_start <= start < end <= chunk.char_end:
        raise ValueError("slice must be a nonempty span within the chunk")
    if start == chunk.char_start and end == chunk.char_end:
        return chunk
    local_start, local_end = start - chunk.char_start, end - chunk.char_start
    text = chunk.text[local_start:local_end]
    metadata = _aggregate(_clip_segments(chunk.segments, start, end)) if chunk.segments else {}
    line_start = chunk.line_start + _line_number(chunk.text, local_start) - 1
    return chunk.model_copy(update={"chunk_id": _identifier(chunk.meeting_id, start, end, "c"),
                                    "text": text, "char_start": start, "char_end": end,
                                    "line_start": line_start,
                                    "line_end": chunk.line_start + _line_number(chunk.text, local_end - 1) - 1,
                                    **metadata})


def build_hierarchy(meeting_id: str, transcript: str, *, config: ChunkingConfig = DEFAULT_CONFIG,
                    segments: list[TranscriptSegment] | None = None, embedder: Any = None) -> ChunkHierarchy:
    """Build retrieval children and return parents over original source offsets.

    Explicit topic regions suppress inferred boundaries. Unmarked regions use
    turn context cosine independently of child strategy, retaining every whole
    continuous turn between detected changes. A safety cap may
    split a parent through a child: ``parent_id`` names the first intersecting
    parent; return packing must include every parent intersecting that child.
    """
    if not isinstance(config, ChunkingConfig):
        raise TypeError("config must be a ChunkingConfig")
    similarity = _Similarity(config, embedder)
    turns, source_segments = _structure(transcript, list(segments or []))
    diagnostics: dict[str, Any] = {
        "version": CHUNKING_VERSION, "semantic_backend": config.semantic_backend,
        "semantic_backend_description": "lexical cosine heuristic (no embeddings)" if config.semantic_backend == "lexical" else "embedding context cosine",
        "explicit_topic_boundaries": 0, "inferred_topic_boundaries": 0,
        "parent_cap_splits": 0, "child_cap_splits": 0, "overlap_turns": config.overlap_turns,
        "turn_count": len(turns),
        "dialogue_boundary_policy": "source-dialogue-guard-v1" if config.protect_dialogue_pairs else "disabled",
        "protected_dialogue_boundary_count": 0,
    }
    child_spans = []
    for turn in turns:
        sentences = _sentence_spans(transcript, turn.start, turn.end)
        cuts = _semantic_cuts(transcript, sentences, config, similarity) if config.child_strategy == "semantic" else []
        points = [turn.start, *cuts, turn.end]
        for start, end in zip(points, points[1:], strict=False):
            bounded = _bounded_spans(transcript, start, end, config.max_child_chars)
            diagnostics["child_cap_splits"] += max(0, len(bounded) - 1)
            child_spans.extend(bounded)
    children = [_chunk(meeting_id, transcript, start, end, index, source_segments, "c")
                for index, (start, end) in enumerate(child_spans)]
    parents: list[Chunk] = []
    if config.parent_strategy == "flat":
        parents = children.copy()
    elif config.parent_strategy == "window":
        for index, child in enumerate(children):
            first, last = max(0, index - config.window_radius), min(len(children) - 1, index + config.window_radius)
            start, end = children[first].char_start, children[last].char_end
            # Keep the hit and spend remaining cap equally around it where possible.
            if end - start > config.max_parent_chars:
                spare = max(0, config.max_parent_chars - len(child.text))
                start = max(start, child.char_start - spare // 2)
                end = min(end, max(child.char_end, start + config.max_parent_chars))
                start = max(children[first].char_start, min(start, end - config.max_parent_chars))
                diagnostics["parent_cap_splits"] += 1
                if len(child.text) > config.max_parent_chars:
                    diagnostics["window_parent_cap_exceeded_for_hit"] = diagnostics.get("window_parent_cap_exceeded_for_hit", 0) + 1
            parent = _chunk(meeting_id, transcript, start, end, index, source_segments, "p")
            parents.append(parent)
            children[index] = child.model_copy(update={"parent_id": parent.chunk_id})
    else:
        regions: list[list[_Turn]] = []
        for turn in turns:
            if regions and regions[-1][-1].region == turn.region:
                regions[-1].append(turn)
            else:
                regions.append([turn])
        diagnostics["explicit_topic_boundaries"] = max(0, len(regions) - 1)
        parent_spans: list[tuple[int, int]] = []
        for region_turns in regions:
            start, end = region_turns[0].start, region_turns[-1].end
            turn_spans = [(turn.start, turn.end) for turn in region_turns]
            cuts = [] if region_turns[0].topic is not None else _semantic_cuts(transcript, turn_spans, config, similarity)
            if config.protect_dialogue_pairs and cuts:
                cuts, protection = protect_dialogue_boundaries(transcript, cuts, region_turns)
                diagnostics["protected_dialogue_boundary_count"] += protection["protected_boundary_count"]
            diagnostics["inferred_topic_boundaries"] += len(cuts)
            points = [start, *cuts, end]
            for left, right in zip(points, points[1:], strict=False):
                bounded = _bounded_spans(transcript, left, right, config.max_parent_chars)
                diagnostics["parent_cap_splits"] += max(0, len(bounded) - 1)
                for cap_start, cap_end in bounded:
                    expanded_start, expanded_end = cap_start, cap_end
                    if config.overlap_turns:
                        # Structural chapter edges are never crossed by overlap.
                        before = [turn for turn in region_turns if turn.end <= cap_start]
                        after = [turn for turn in region_turns if turn.start >= cap_end]
                        desired_start = before[-config.overlap_turns].start if len(before) >= config.overlap_turns else (before[0].start if before else cap_start)
                        desired_end = after[min(config.overlap_turns, len(after)) - 1].end if after else cap_end
                        if desired_end - desired_start <= config.max_parent_chars:
                            expanded_start, expanded_end = desired_start, desired_end
                        else:
                            diagnostics["overlap_skipped_for_cap"] = diagnostics.get("overlap_skipped_for_cap", 0) + 1
                    parent_spans.append((expanded_start, expanded_end))
        parents = [_chunk(meeting_id, transcript, start, end, index, source_segments, "p")
                   for index, (start, end) in enumerate(parent_spans)]
        for index, child in enumerate(children):
            primary = next((parent for parent in parents if parent.char_start <= child.char_start < parent.char_end), None)
            children[index] = child.model_copy(update={"parent_id": primary.chunk_id if primary else None})
    diagnostics.update({"child_count": len(children), "parent_count": len(parents),
                        "source_characters": len(transcript),
                        "children_crossing_parent_boundaries": sum(
                            1 for child in children if config.parent_strategy == "topic" and
                            not any(parent.char_start <= child.char_start and parent.char_end >= child.char_end for parent in parents))})
    return ChunkHierarchy(children=children, parents=parents, diagnostics=diagnostics,
                          transcript=transcript, config=config)


def hierarchy_from_chunks(chunks: list[Chunk], *, config: ChunkingConfig = DEFAULT_CONFIG,
                          embedder: Any = None) -> ChunkHierarchy:
    """Rebuild from the full, contiguous authoritative stored source partition."""
    if not chunks:
        return build_hierarchy("", "", config=config, embedder=embedder)
    ordered = sorted(chunks, key=lambda chunk: (chunk.char_start, chunk.char_end))
    meeting_id = ordered[0].meeting_id
    cursor = 0
    source_segments: list[TranscriptSegment] = []
    for chunk in ordered:
        if chunk.meeting_id != meeting_id or chunk.char_start != cursor or chunk.char_end - chunk.char_start != len(chunk.text):
            raise ValueError("chunks must be a complete contiguous source partition from one meeting")
        source_segments.extend(_clip_segments(chunk.segments, chunk.char_start, chunk.char_end))
        cursor = chunk.char_end
    return build_hierarchy(meeting_id, "".join(chunk.text for chunk in ordered), config=config,
                           segments=_merge_segments(source_segments), embedder=embedder)
