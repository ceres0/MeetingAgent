"""Version 3: source-first, independently optimized parent and child boundaries.

The parent objective is a bounded global partition, not a sequence of threshold
decisions. Its cosine disagreement term measures topic cohesion; the per-segment
penalty discourages fragmentation, and a weak size prior expresses a context
budget preference. None of these terms uses evaluation questions or gold spans.

Canonical topic regions are computed *before* retrieval children. Consequently
the turn baseline is a topic-aligned turn baseline: v2's original whole-turn
baseline remains available in ``chunking.py`` for historical comparisons.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, replace
from typing import Any

from meeting_agent.chunking import (
    ChunkHierarchy,
    _bounded_spans,
    _chunk,
    _content,
    _sentence_spans,
    _Similarity,
    _structure,
)
from meeting_agent.schemas import Chunk, TranscriptSegment

SEMANTIC_CHUNKING_VERSION = "semantic-hierarchy-v3"
_DEPENDENT_LEAD = re.compile(
    r"^(?:because\b|therefore\b|thus\b|hence\b|however\b|but\b|"
    r"so\b|actually\b|correction\b|to clarify\b|as a result\b|"
    r"因为|因此|所以|但是|不过|然而|更正|纠正|准确地说|这意味着)",
    re.IGNORECASE,
)
_REFERENCE_LEAD = re.compile(
    r"^(?:this\b|that\b|these\b|those\b|it\b|they\b|"
    r"这个|那个|这些|那些|该方案|该问题|它|这点|对此)", re.IGNORECASE,
)
_ACKNOWLEDGEMENT = re.compile(
    r"^(?:yes\b|no\b|yeah\b|yep\b|okay\b|ok\b|right\b|agreed\b|"
    r"sure\b|exactly\b|嗯|对|好的|收到|同意|没错)", re.IGNORECASE,
)


@dataclass(frozen=True)
class SemanticChunkingConfig:
    child_strategy: str = "semantic"
    parent_strategy: str = "topic"
    semantic_backend: str = "lexical"
    max_child_chars: int = 900
    min_child_chars: int = 80
    child_similarity_threshold: float = 0.55
    min_parent_chars: int = 400
    target_parent_chars: int = 2000
    max_parent_chars: int = 6000
    parent_cohesion_weight: float = 2.5
    parent_boundary_penalty: float = 0.22
    parent_size_weight: float = 0.12
    context_unit_chars: int = 180
    window_radius: int = 1

    def __post_init__(self) -> None:
        for field, choices in (
            ("child_strategy", {"turn", "semantic"}),
            ("parent_strategy", {"flat", "window", "topic"}),
            ("semantic_backend", {"lexical", "embedding"}),
        ):
            if getattr(self, field) not in choices:
                raise ValueError(f"{field} must be one of {sorted(choices)}")
        for field in (
            "max_child_chars", "min_child_chars", "min_parent_chars", "target_parent_chars",
            "max_parent_chars", "context_unit_chars",
        ):
            if type(getattr(self, field)) is not int or getattr(self, field) < 1:
                raise ValueError(f"{field} must be a positive integer")
        if self.min_child_chars > self.max_child_chars:
            raise ValueError("min_child_chars must not exceed max_child_chars")
        if not self.min_parent_chars <= self.target_parent_chars <= self.max_parent_chars:
            raise ValueError("parent sizes must satisfy minimum <= target <= maximum")
        if type(self.window_radius) is not int or self.window_radius < 0:
            raise ValueError("window_radius must be a nonnegative integer")
        for field in ("parent_cohesion_weight", "parent_boundary_penalty", "parent_size_weight"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{field} must be finite and nonnegative")
        value = self.child_similarity_threshold
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not -1 <= value <= 1:
            raise ValueError("child_similarity_threshold must be finite and between -1 and 1")


DEFAULT_SEMANTIC_CONFIG = SemanticChunkingConfig()
# These five source-only priors are declared before any boundary calibration.
# Each variant changes a single parent parameter relative to balanced.
PARENT_CALIBRATION_CONFIGS = {
    "balanced": DEFAULT_SEMANTIC_CONFIG,
    "compact": replace(DEFAULT_SEMANTIC_CONFIG, target_parent_chars=1200),
    "broad": replace(DEFAULT_SEMANTIC_CONFIG, target_parent_chars=3000),
    "cohesion": replace(DEFAULT_SEMANTIC_CONFIG, parent_cohesion_weight=4.0),
    "conservative": replace(DEFAULT_SEMANTIC_CONFIG, parent_boundary_penalty=0.4),
}


@dataclass(frozen=True)
class _Unit:
    start: int
    end: int
    content: str


def _dependency_reason(before: str, after: str) -> str | None:
    """Conservative local discourse cues, not a claim of coreference resolution."""
    before, after = _content(before).strip(), _content(after).strip()
    if before.endswith(("?", "？")):
        return "adjacent_question_reply"
    if _DEPENDENT_LEAD.match(after):
        return "causal_or_correction_lead"
    if len(after) <= 160 and _REFERENCE_LEAD.match(after):
        return "short_referential_lead"
    if len(after) <= 45 and _ACKNOWLEDGEMENT.match(after):
        return "short_acknowledgement"
    if not after:
        return "empty_content"
    return None


def _atoms(transcript: str, turns: list, start: int, end: int,
           maximum: int, diagnostics: dict) -> list[tuple[int, int]]:
    atoms = []
    for turn in turns:
        low, high = max(start, turn.start), min(end, turn.end)
        if low >= high:
            continue
        for left, right in _sentence_spans(transcript, low, high):
            pieces = _bounded_spans(transcript, left, right, maximum)
            diagnostics["parent_atomic_cap_splits"] += max(0, len(pieces) - 1)
            atoms.extend(pieces)
    return atoms


def _units(transcript: str, atoms: list[tuple[int, int]], config: SemanticChunkingConfig,
           diagnostics: dict) -> list[_Unit]:
    """Batch short source sentences into context units, preserving safe edges.

    An intact long sentence or protected dialogue can exceed the context-unit
    target. Only the separately reported parent safety cap can force a cut.
    """
    if not atoms:
        return []
    units = []
    start = atoms[0][0]
    for index, (left, right) in enumerate(atoms):
        if index + 1 == len(atoms):
            units.append(_Unit(start, right, _content(transcript[start:right])))
            break
        next_left, next_right = atoms[index + 1]
        reason = _dependency_reason(transcript[left:right], transcript[next_left:next_right])
        forced = next_right - start > config.max_parent_chars
        target_reached = right - start >= config.context_unit_chars
        next_overshoots = (
            right - start >= config.context_unit_chars // 2
            and next_right - start > config.context_unit_chars * 1.4
        )
        if reason:
            diagnostics["protected_dialogue_boundary_count"] += 1
        if forced or (reason is None and (target_reached or next_overshoots)):
            if forced and reason:
                diagnostics["dependency_safety_overrides"] += 1
            units.append(_Unit(start, right, _content(transcript[start:right])))
            start = right
    return units


def _global_partition(units: list[_Unit], config: SemanticChunkingConfig,
                      similarity: _Similarity, diagnostics: dict) -> list[tuple[int, int]]:
    """Exact DP over legal context-unit edges, bounded by maximum source length.

    Let w_i be unit source characters / target_parent_chars. A segment's cost is
    cohesion_weight * sum_{i<j}(w_i*w_j*(1-cos(i,j))) / sum_i(w_i)
    + boundary_penalty + size_weight * (source_chars / target - 1)^2.
    The pairwise sum is evaluated once per feasible unit pair. For a zero-vector
    lexical body the shared similarity helper treats the comparison as neutral.
    """
    if not units:
        return []
    count = len(units)
    weights = [(unit.end - unit.start) / config.target_parent_chars for unit in units]
    # Only unit pairs which could share a capped parent need cosine scores.
    pair_indices = [(left, right) for right in range(count) for left in range(right)
                    if units[right].end - units[left].start <= config.max_parent_chars]
    pairs = [(units[left].content, units[right].content) for left, right in pair_indices]
    scores = similarity.score(pairs)
    disagreement = {(left, right): weights[left] * weights[right] * max(0.0, 1.0 - score)
                    for (left, right), score in zip(pair_indices, scores, strict=True)}
    diagnostics["parent_similarity_pairs"] += len(pairs)
    # Prefix sums per left unit make each DP segment cost an O(1) update.
    row_prefix: dict[int, list[float]] = {}
    for left in range(count):
        prefix = [0.0]
        for right in range(left + 1, count):
            if units[right].end - units[left].start > config.max_parent_chars:
                break
            prefix.append(prefix[-1] + disagreement[left, right])
        row_prefix[left] = prefix

    def solve(relax_minimum: bool) -> tuple[list[int], float] | None:
        best = [0.0, *([math.inf] * count)]
        previous = [-1] * (count + 1)
        for stop in range(1, count + 1):
            total_weight = impurity = 0.0
            for first in range(stop - 1, -1, -1):
                length = units[stop - 1].end - units[first].start
                if length > config.max_parent_chars:
                    break
                total_weight += weights[first]
                impurity += row_prefix[first][stop - first - 1]
                undersized = length < config.min_parent_chars and not (first == 0 and stop == count)
                if undersized and not relax_minimum:
                    continue
                cost = (
                    config.parent_cohesion_weight * impurity / total_weight
                    + config.parent_boundary_penalty
                    + config.parent_size_weight * (length / config.target_parent_chars - 1) ** 2
                )
                if undersized:
                    cost += 1 + (config.min_parent_chars - length) / config.min_parent_chars
                candidate = best[first] + cost
                # Deterministic ties keep the first encountered (latest) boundary.
                if candidate < best[stop] - 1e-12:
                    best[stop], previous[stop] = candidate, first
        if previous[count] < 0:
            return None
        points, cursor = [count], count
        while cursor > 0:
            cursor = previous[cursor]
            points.append(cursor)
        return list(reversed(points)), best[count]

    result = solve(False)
    if result is None:
        diagnostics["parent_minimum_relaxed_regions"] += 1
        result = solve(True)
    if result is None:  # Every atomic span is capped; this is an internal invariant.
        raise RuntimeError("no feasible capped parent partition")
    points, objective = result
    diagnostics["parent_objective"] += objective
    spans = [(units[first].start, units[stop - 1].end)
             for first, stop in zip(points, points[1:], strict=False)]
    diagnostics["parent_undersized_segments"] += sum(
        end - start < config.min_parent_chars for start, end in spans
    )
    return spans


def _child_spans(transcript: str, start: int, end: int, config: SemanticChunkingConfig,
                 similarity: _Similarity, diagnostics: dict) -> list[tuple[int, int]]:
    cuts: list[int] = []
    if config.child_strategy == "semantic":
        atoms = _sentence_spans(transcript, start, end)
        # Child candidates have their own minimum. Parent unit size is not reused
        # as a child threshold, and this computation cannot alter parent regions.
        child_config = replace(config, context_unit_chars=max(config.min_child_chars, 100))
        scratch = {"protected_dialogue_boundary_count": 0, "dependency_safety_overrides": 0}
        units = _units(transcript, atoms, child_config, scratch)
        scores = similarity.score([(left.content, right.content)
                                   for left, right in zip(units, units[1:], strict=False)])
        previous = start
        for unit, score in zip(units[1:], scores, strict=True):
            point = unit.start
            if (score < config.child_similarity_threshold and
                    point - previous >= config.min_child_chars and
                    end - point >= config.min_child_chars):
                cuts.append(point)
                previous = point
    result = []
    for left, right in zip([start, *cuts], [*cuts, end], strict=True):
        bounded = _bounded_spans(transcript, left, right, config.max_child_chars)
        diagnostics["child_cap_splits"] += max(0, len(bounded) - 1)
        result.extend(bounded)
    return result


def _v3_chunk(meeting_id: str, transcript: str, start: int, end: int, ordinal: int,
              segments: list[TranscriptSegment], kind: str) -> Chunk:
    digest = hashlib.sha256(
        f"{SEMANTIC_CHUNKING_VERSION}:{meeting_id}:{start}:{end}:{kind}".encode()
    ).hexdigest()[:24]
    return _chunk(meeting_id, transcript, start, end, ordinal, segments, kind).model_copy(
        update={"chunk_id": f"{kind}_{digest}", "chunking_version": SEMANTIC_CHUNKING_VERSION}
    )


def build_semantic_hierarchy(meeting_id: str, transcript: str, *,
                             config: SemanticChunkingConfig = DEFAULT_SEMANTIC_CONFIG,
                             segments: list[TranscriptSegment] | None = None,
                             embedder: Any = None) -> ChunkHierarchy:
    """Create lossless children and independently optimized, containing parents."""
    if not isinstance(config, SemanticChunkingConfig):
        raise TypeError("config must be a SemanticChunkingConfig")
    similarity = _Similarity(config, embedder)
    turns, source_segments = _structure(transcript, list(segments or []))
    diagnostics: dict[str, Any] = {
        "version": SEMANTIC_CHUNKING_VERSION,
        "semantic_backend": config.semantic_backend,
        "semantic_backend_description": (
            "lexical cosine cohesion heuristic (no embeddings)"
            if config.semantic_backend == "lexical" else "embedding context-unit cohesion"
        ),
        "parent_algorithm": "bounded-global-cohesion-dp-v1",
        "turn_baseline": "topic-aligned turn",
        "dialogue_boundary_policy": "source-discourse-cues-v3",
        "turn_count": len(turns), "explicit_topic_boundaries": 0,
        "inferred_topic_boundaries": 0, "parent_cap_splits": 0,
        "parent_atomic_cap_splits": 0, "child_cap_splits": 0,
        "protected_dialogue_boundary_count": 0, "dependency_safety_overrides": 0,
        "parent_minimum_relaxed_regions": 0, "parent_undersized_segments": 0,
        "parent_similarity_pairs": 0, "parent_objective": 0.0,
        "context_unit_count": 0, "overlap_turns": 0,
    }
    regions: list[list] = []
    for turn in turns:
        if regions and regions[-1][-1].region == turn.region:
            regions[-1].append(turn)
        else:
            regions.append([turn])
    diagnostics["explicit_topic_boundaries"] = max(0, len(regions) - 1)
    topic_spans = []
    for region in regions:
        start, end = region[0].start, region[-1].end
        if region[0].topic is not None:
            spans = _bounded_spans(transcript, start, end, config.max_parent_chars)
            diagnostics["parent_cap_splits"] += len(spans) - 1
        else:
            atoms = _atoms(transcript, region, start, end, config.max_parent_chars, diagnostics)
            units = _units(transcript, atoms, config, diagnostics)
            diagnostics["context_unit_count"] += len(units)
            spans = _global_partition(units, config, similarity, diagnostics)
            diagnostics["inferred_topic_boundaries"] += len(spans) - 1
        topic_spans.extend(spans)
    child_spans = []
    # Intersections guarantee strict containment, including a single long turn
    # which crosses multiple inferred topics or an explicit parent safety cap.
    for start, end in topic_spans:
        for turn in turns:
            low, high = max(start, turn.start), min(end, turn.end)
            if low < high:
                child_spans.extend(_child_spans(transcript, low, high, config, similarity, diagnostics))
    children = [_v3_chunk(meeting_id, transcript, start, end, index, source_segments, "c")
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
            parent = _v3_chunk(meeting_id, transcript, start, end, index, source_segments, "p")
            parents.append(parent)
            children[index] = child.model_copy(update={"parent_id": parent.chunk_id})
    else:
        parents = [_v3_chunk(meeting_id, transcript, start, end, index, source_segments, "p")
                   for index, (start, end) in enumerate(topic_spans)]
        parent_index = 0
        for index, child in enumerate(children):
            while parents[parent_index].char_end <= child.char_start:
                parent_index += 1
            parent = parents[parent_index]
            if not parent.char_start <= child.char_start < child.char_end <= parent.char_end:
                raise RuntimeError("canonical topic parent must contain its child")
            children[index] = child.model_copy(update={"parent_id": parent.chunk_id})
    diagnostics.update({
        "child_count": len(children), "parent_count": len(parents),
        "source_characters": len(transcript), "children_crossing_parent_boundaries": 0,
        "canonical_topic_spans": [{"char_start": start, "char_end": end} for start, end in topic_spans],
        "embedded_or_tokenized_context_count": len(similarity.vectors),
    })
    return ChunkHierarchy(children=children, parents=parents, diagnostics=diagnostics,
                          transcript=transcript, config=config)
