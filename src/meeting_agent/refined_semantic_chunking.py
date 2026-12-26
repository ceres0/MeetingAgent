"""V3.1: fine source boundaries with pooled multiscale semantic evidence.

V3's ~180-character embedding units also restricted its candidate boundaries.
This revision separates those concerns: every complete source sentence/turn
edge is a candidate, while normalized source-body vectors are reused in weighted
220/700-character context pools. A bounded global DP combines cohesion valleys,
generic discourse transitions, timestamp gaps, soft dependency costs and a weak
size prior. It does not claim that local discourse cues resolve coreference.

The historical v3 implementation and its calibration records remain unchanged.
"""

from __future__ import annotations

import hashlib
import math
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from typing import Any

from meeting_agent.chunking import ChunkHierarchy, _bounded_spans, _content, _Similarity, _structure
from meeting_agent.schemas import Chunk, TranscriptSegment
from meeting_agent.semantic_chunking import (
    SemanticChunkingConfig,
    _atoms,
    _child_spans,
    _dependency_reason,
    _v3_chunk,
)

REFINED_CHUNKING_VERSION = "semantic-hierarchy-v3.1"
_FILLER = re.compile(
    r"^(?:(?:uh|um|erm|hmm?|mm|mm-hmm|yeah|yep|yes|okay|ok|right|so|well|oh|ah)"
    r"[\s,.!?-]*)+$", re.IGNORECASE,
)
_INTRO = re.compile(r"^(?:okay|ok|right|so|now|well|but first|and next|any more)\b", re.IGNORECASE)
_TRANSITION = re.compile(
    r"\b(?:mov(?:e|ing) on|go on with|turn(?:ing)? to|switch(?:ing)? to|"
    r"return(?:ing)? to|brings? us to|next (?:topic|item|point|question)|"
    r"let['’]?s (?:start|begin|move|turn|discuss|go)|"
    r"(?:end|close|wrap up|adjourn)(?:.{0,24})?(?:meeting|discussion|session)|"
    r"end this|(?:first|next|now).{0,24}(?:discuss|review|present|evaluate|talk about))\b|"
    r"(?:下一个(?:议题|问题)|接下来(?:讨论|看|讲)|转到|回到.{0,12}(?:议题|问题)|"
    r"开始讨论|结束(?:会议|讨论)|会议结束)", re.IGNORECASE,
)


@dataclass(frozen=True)
class RefinedSemanticChunkingConfig(SemanticChunkingConfig):
    min_parent_chars: int = 120
    target_parent_chars: int = 3000
    parent_cohesion_weight: float = 2.0
    parent_boundary_penalty: float = 0.32
    parent_size_weight: float = 0.03
    short_context_chars: int = 220
    long_context_chars: int = 700
    transition_weight: float = 0.35
    dependency_penalty: float = 0.30
    pause_weight: float = 0.08
    strong_boundary_margin: float = 0.08
    minimum_edge_segment_chars: int = 40

    def __post_init__(self) -> None:
        super().__post_init__()
        for field in ("short_context_chars", "long_context_chars", "minimum_edge_segment_chars"):
            if type(getattr(self, field)) is not int or getattr(self, field) < 1:
                raise ValueError(f"{field} must be a positive integer")
        if self.short_context_chars >= self.long_context_chars:
            raise ValueError("short_context_chars must be smaller than long_context_chars")
        if self.minimum_edge_segment_chars > self.min_parent_chars:
            raise ValueError("minimum_edge_segment_chars must not exceed min_parent_chars")
        for field in ("transition_weight", "dependency_penalty", "pause_weight", "strong_boundary_margin"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{field} must be finite and nonnegative")


DEFAULT_REFINED_CONFIG = RefinedSemanticChunkingConfig()
# Declared before v3.1 DEV scoring. Each arm changes a single parameter.
PARENT_REFINEMENT_CONFIGS = {
    "refined_balanced": DEFAULT_REFINED_CONFIG,
    "refined_sensitive": replace(DEFAULT_REFINED_CONFIG, parent_boundary_penalty=0.24),
    "refined_conservative": replace(DEFAULT_REFINED_CONFIG, parent_boundary_penalty=0.42),
    "refined_discourse": replace(DEFAULT_REFINED_CONFIG, transition_weight=0.55),
}


def _informative_body(text: str) -> str:
    body = _content(text).strip()
    return "" if len(body) <= 45 and _FILLER.fullmatch(body) else body


def _cosine(first: list[float], second: list[float]) -> float:
    norm = math.sqrt(sum(value * value for value in first) * sum(value * value for value in second))
    return sum(left * right for left, right in zip(first, second, strict=True)) / norm if norm else 1.0


def _pooled_context_scores(bodies: list[str], config: RefinedSemanticChunkingConfig,
                           similarity: _Similarity) -> tuple[list[float], list[float], list[int]]:
    """Embed each unique informative source body once; pool by body characters.

    Pooling normalized vectors is an explicit approximation to embedding a
    concatenated context. Empty acknowledgements carry no semantic vector mass
    but remain available as exact source boundary locations.
    """
    cumulative = [0]
    for body in bodies:
        cumulative.append(cumulative[-1] + len(body))
    if config.semantic_backend == "embedding":
        similarity.score([(body, body) for body in bodies if body])
        dimension = len(next(iter(similarity.vectors.values()))) if similarity.vectors else 1
        prefix = [[0.0] * dimension]
        for body in bodies:
            vector = similarity.vectors.get(body)
            scale = len(body) / math.sqrt(sum(value * value for value in vector)) if vector else 0.0
            prefix.append([before + scale * value for before, value in zip(
                prefix[-1], vector or [0.0] * dimension, strict=True,
            )])

        def compare(low: int, middle: int, high: int) -> float:
            first = [right - left for left, right in zip(prefix[low], prefix[middle], strict=True)]
            second = [right - left for left, right in zip(prefix[middle], prefix[high], strict=True)]
            return _cosine(first, second)
    else:
        def compare(low: int, middle: int, high: int) -> float:
            left, right = " ".join(bodies[low:middle]), " ".join(bodies[middle:high])
            return similarity.score([(left, right)])[0]

    results = []
    for width in (config.short_context_chars, config.long_context_chars):
        scores = [1.0]
        for index in range(1, len(bodies)):
            low = bisect_right(cumulative, cumulative[index] - width) - 1
            high = bisect_left(cumulative, cumulative[index] + width)
            scores.append(compare(max(0, low), index, min(len(bodies), high)))
        scores.append(1.0)
        results.append(scores)
    return results[0], results[1], cumulative


def _transition_strength(bodies: list[str], index: int) -> float:
    current = bodies[index].strip()
    if _TRANSITION.search(current[:180]):
        return 1.0
    if not _INTRO.match(current):
        return 0.0
    if len(current) > 45:
        return 0.15
    # A short "Okay/So" can introduce the transition which follows it. Search
    # a bounded body context; this is source-only, with no meeting/domain rules.
    following, length = [], 0
    for body in bodies[index + 1:index + 9]:
        following.append(body)
        length += len(body)
        if length >= 160:
            break
    return 0.8 if _TRANSITION.search(" ".join(following)) else 0.15


def _boundary_evidence(transcript: str, atoms: list[tuple[int, int]],
                       source_segments: list[TranscriptSegment], config: RefinedSemanticChunkingConfig,
                       similarity: _Similarity, diagnostics: dict) -> tuple[list[float], list[dict]]:
    raw_bodies = [_content(transcript[start:end]).strip() for start, end in atoms]
    bodies = [_informative_body(transcript[start:end]) for start, end in atoms]
    short, long, cumulative = _pooled_context_scores(bodies, config, similarity)
    pooled = [0.45 * first + 0.55 * second for first, second in zip(short, long, strict=True)]
    timestamps, segment_index = [], 0
    for start, _ in atoms:
        while segment_index + 1 < len(source_segments) and source_segments[segment_index].char_end <= start:
            segment_index += 1
        timestamps.append(source_segments[segment_index].timestamp_start if source_segments else None)
    evidence, details = [], []
    for index in range(1, len(atoms)):
        contrast = 0.0
        for radius, weight in ((config.short_context_chars * 2, 0.45), (config.long_context_chars * 2, 0.55)):
            low = max(1, bisect_left(cumulative, cumulative[index] - radius))
            high = min(len(atoms), bisect_right(cumulative, cumulative[index] + radius))
            left_peak = max(pooled[low:index + 1], default=pooled[index])
            right_peak = max(pooled[index:high], default=pooled[index])
            contrast += weight * max(0.0, (left_peak + right_peak) / 2 - pooled[index])
        novelty = max(0.0, 0.72 - pooled[index])
        salience = 0.65 * contrast + 0.35 * novelty
        transition = _transition_strength(raw_bodies, index)
        dependency = _dependency_reason(transcript[atoms[index - 1][0]:atoms[index - 1][1]],
                                        transcript[atoms[index][0]:atoms[index][1]])
        dependency_cost = 0.0
        if dependency and transition < 0.8:
            # "So/But/Okay" alone is ambiguous in spontaneous speech. A short
            # acknowledgement is a soft attachment cue, not a forbidden edge.
            factor = 0.25 if _INTRO.match(raw_bodies[index]) else 1.0
            dependency_cost = config.dependency_penalty * factor
            diagnostics["soft_dependency_edge_count"] += 1
        gap = 0.0
        if timestamps[index] is not None and timestamps[index - 1] is not None:
            gap = min(1.0, max(0.0, timestamps[index] - timestamps[index - 1] - 2) / 8)
        evidence.append((salience, transition, gap, dependency_cost))
        details.append({
            "char_start": atoms[index][0], "short_context_cosine": short[index],
            "long_context_cosine": long[index], "cohesion_valley": contrast,
            "transition_strength": transition, "dependency": dependency,
        })
    rewards = [0.0]
    for index, (salience, transition, gap, dependency_cost) in enumerate(evidence, start=1):
        low = max(1, bisect_left(cumulative, cumulative[index] - config.short_context_chars))
        high = min(len(atoms), bisect_right(cumulative, cumulative[index] + config.short_context_chars))
        # A single broad cosine valley must not pay several rewards to nearby
        # cuts. Retain all source edges for safety/transition cuts, but credit
        # semantic salience once per local peak. Stable ties prefer a discourse
        # introduction, then a pause, then the earliest exact source location.
        peak = max(range(low, high), key=lambda candidate: (
            *evidence[candidate - 1][:3], -candidate,
        ), default=index)
        peak_salience = salience if index == peak else 0.0
        reward = (config.parent_cohesion_weight * peak_salience
                  + config.transition_weight * transition + config.pause_weight * gap - dependency_cost)
        rewards.append(reward)
        details[index - 1].update({"semantic_local_peak": index == peak, "boundary_reward": reward})
    rewards.append(0.0)
    diagnostics["context_unit_count"] += sum(bool(body) for body in bodies)
    diagnostics["fine_boundary_candidate_count"] += max(0, len(atoms) - 1)
    return rewards, details


def _partition_boundaries(atoms: list[tuple[int, int]], rewards: list[float],
                          config: RefinedSemanticChunkingConfig, diagnostics: dict) -> list[tuple[int, int]]:
    """Globally minimize cut cost minus local evidence under source size bounds.

    Each segment costs boundary_penalty + size_weight * (length/target - 1)^2,
    minus the selected right edge's evidence reward. Source endpoints carry no
    evidence reward. Global DP avoids a greedy early cut forcing a poor tail.
    """
    count = len(atoms)
    if not count:
        return []

    def solve(relax_minimum: bool) -> tuple[list[int], float] | None:
        best = [0.0, *([math.inf] * count)]
        previous = [-1] * (count + 1)
        for stop in range(1, count + 1):
            for first in range(stop - 1, -1, -1):
                length = atoms[stop - 1][1] - atoms[first][0]
                if length > config.max_parent_chars:
                    break
                strong = max(rewards[first], rewards[stop]) >= config.parent_boundary_penalty + config.strong_boundary_margin
                minimum = (config.minimum_edge_segment_chars
                           if first == 0 or stop == count or strong else config.min_parent_chars)
                undersized = length < minimum and not (first == 0 and stop == count)
                if undersized and not relax_minimum:
                    continue
                cost = (config.parent_boundary_penalty - rewards[stop]
                        + config.parent_size_weight * (length / config.target_parent_chars - 1) ** 2)
                if undersized:
                    cost += 1 + (minimum - length) / minimum
                candidate = best[first] + cost
                if candidate < best[stop] - 1e-12:
                    best[stop], previous[stop] = candidate, first
        if previous[count] < 0:
            return None
        points, cursor = [count], count
        while cursor:
            cursor = previous[cursor]
            points.append(cursor)
        return list(reversed(points)), best[count]

    result = solve(False)
    if result is None:
        diagnostics["parent_minimum_relaxed_regions"] += 1
        result = solve(True)
    if result is None:
        raise RuntimeError("no feasible capped refined parent partition")
    points, objective = result
    diagnostics["parent_objective"] += objective
    spans = [(atoms[first][0], atoms[stop - 1][1]) for first, stop in zip(points, points[1:], strict=False)]
    diagnostics["parent_undersized_segments"] += sum(end - start < config.min_parent_chars for start, end in spans)
    return spans


def _refined_chunk(meeting_id: str, transcript: str, start: int, end: int, ordinal: int,
                   segments: list[TranscriptSegment], kind: str) -> Chunk:
    digest = hashlib.sha256(f"{REFINED_CHUNKING_VERSION}:{meeting_id}:{start}:{end}:{kind}".encode()).hexdigest()[:24]
    return _v3_chunk(meeting_id, transcript, start, end, ordinal, segments, kind).model_copy(
        update={"chunk_id": f"{kind}_{digest}", "chunking_version": REFINED_CHUNKING_VERSION}
    )


def build_refined_semantic_hierarchy(meeting_id: str, transcript: str, *,
                                     config: RefinedSemanticChunkingConfig = DEFAULT_REFINED_CONFIG,
                                     segments: list[TranscriptSegment] | None = None,
                                     embedder: Any = None) -> ChunkHierarchy:
    if not isinstance(config, RefinedSemanticChunkingConfig):
        raise TypeError("config must be a RefinedSemanticChunkingConfig")
    similarity = _Similarity(config, embedder)
    turns, source_segments = _structure(transcript, list(segments or []))
    diagnostics: dict[str, Any] = {
        "version": REFINED_CHUNKING_VERSION, "semantic_backend": config.semantic_backend,
        "semantic_backend_description": (
            "body-character weighted pooling of normalized source-body embeddings"
            if config.semantic_backend == "embedding" else "lexical context cosine heuristic (no embeddings)"
        ),
        "parent_algorithm": "fine-source-multiscale-boundary-dp-v1",
        "turn_baseline": "topic-aligned turn", "turn_count": len(turns),
        "dialogue_boundary_policy": "soft-source-discourse-cues-v3.1",
        "explicit_topic_boundaries": 0, "inferred_topic_boundaries": 0,
        "parent_cap_splits": 0, "parent_atomic_cap_splits": 0, "child_cap_splits": 0,
        "parent_minimum_relaxed_regions": 0, "parent_undersized_segments": 0,
        "parent_objective": 0.0, "context_unit_count": 0,
        "soft_dependency_edge_count": 0, "fine_boundary_candidate_count": 0,
        "overlap_turns": 0,
    }
    regions: list[list] = []
    for turn in turns:
        if regions and regions[-1][-1].region == turn.region:
            regions[-1].append(turn)
        else:
            regions.append([turn])
    diagnostics["explicit_topic_boundaries"] = max(0, len(regions) - 1)
    topic_spans, boundary_details = [], []
    for region in regions:
        start, end = region[0].start, region[-1].end
        if region[0].topic is not None:
            spans = _bounded_spans(transcript, start, end, config.max_parent_chars)
            diagnostics["parent_cap_splits"] += len(spans) - 1
        else:
            atoms = _atoms(transcript, region, start, end, config.max_parent_chars, diagnostics)
            rewards, details = _boundary_evidence(transcript, atoms, source_segments, config, similarity, diagnostics)
            spans = _partition_boundaries(atoms, rewards, config, diagnostics)
            boundary_details.extend(details)
            diagnostics["inferred_topic_boundaries"] += len(spans) - 1
        topic_spans.extend(spans)
    child_spans = []
    for start, end in topic_spans:
        for turn in turns:
            low, high = max(start, turn.start), min(end, turn.end)
            if low < high:
                child_spans.extend(_child_spans(transcript, low, high, config, similarity, diagnostics))
    children = [_refined_chunk(meeting_id, transcript, start, end, index, source_segments, "c")
                for index, (start, end) in enumerate(child_spans)]
    if config.parent_strategy == "flat":
        parents = children.copy()
    elif config.parent_strategy == "window":
        parents = []
        for index, child in enumerate(children):
            first, last = max(0, index - config.window_radius), min(len(children) - 1, index + config.window_radius)
            start, end = children[first].char_start, children[last].char_end
            if end - start > config.max_parent_chars:
                spare = config.max_parent_chars - len(child.text)
                start = max(start, child.char_start - spare // 2)
                end = min(end, max(child.char_end, start + config.max_parent_chars))
                start = max(children[first].char_start, min(start, end - config.max_parent_chars))
                diagnostics["parent_cap_splits"] += 1
            parent = _refined_chunk(meeting_id, transcript, start, end, index, source_segments, "p")
            parents.append(parent)
            children[index] = child.model_copy(update={"parent_id": parent.chunk_id})
    else:
        parents = [_refined_chunk(meeting_id, transcript, start, end, index, source_segments, "p")
                   for index, (start, end) in enumerate(topic_spans)]
        parent_index = 0
        for index, child in enumerate(children):
            while parents[parent_index].char_end <= child.char_start:
                parent_index += 1
            parent = parents[parent_index]
            if not parent.char_start <= child.char_start < child.char_end <= parent.char_end:
                raise RuntimeError("refined canonical parent must contain its child")
            children[index] = child.model_copy(update={"parent_id": parent.chunk_id})
    selected_boundaries = {start for start, _ in topic_spans[1:]}
    diagnostics.update({
        "child_count": len(children), "parent_count": len(parents),
        "source_characters": len(transcript), "children_crossing_parent_boundaries": 0,
        "canonical_topic_spans": [{"char_start": start, "char_end": end} for start, end in topic_spans],
        "selected_boundary_evidence": [row for row in boundary_details if row["char_start"] in selected_boundaries],
        "embedded_or_tokenized_context_count": len(similarity.vectors),
    })
    return ChunkHierarchy(children=children, parents=parents, diagnostics=diagnostics,
                          transcript=transcript, config=config)
