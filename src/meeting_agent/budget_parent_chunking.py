"""Separate source chapters and semantic regions from budgeted return passages.

The single size rule is derived from the return contract, never from questions:
target = context_budget // top_k; maximum = min(original cap, target * 1.5).
The 50% allowance permits bounded semantic dependency context. Original v3.1
weights remain fixed. Fine boundaries cannot cross an existing semantic region.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, replace
from typing import Any

from meeting_agent.chunking import ChunkHierarchy, _chunk, _Similarity, _structure
from meeting_agent.refined_semantic_chunking import (
    RefinedSemanticChunkingConfig,
    _boundary_evidence,
    _partition_boundaries,
)
from meeting_agent.schemas import Chunk, TranscriptSegment
from meeting_agent.semantic_chunking import _atoms, _child_spans
from meeting_agent.source_topic_chunking import build_source_refined_hierarchy

BUDGET_CHUNKING_VERSION = "source-budget-passage-v1"


def budget_config(config: RefinedSemanticChunkingConfig, context_budget: int, top_k: int):
    if type(context_budget) is not int or type(top_k) is not int or min(context_budget, top_k) < 1:
        raise ValueError("context_budget and top_k must be positive integers")
    target = context_budget // top_k
    if target < 1:
        raise ValueError("context_budget must allow at least one character per passage")
    maximum = min(config.max_parent_chars, target + target // 2)
    target = min(target, maximum)
    minimum = min(config.min_parent_chars, target)
    return replace(config, target_parent_chars=target, max_parent_chars=maximum,
                   min_parent_chars=minimum,
                   minimum_edge_segment_chars=min(config.minimum_edge_segment_chars, minimum))


def _budget_chunk(meeting_id: str, transcript: str, start: int, end: int, ordinal: int,
                  segments: list[TranscriptSegment], kind: str) -> Chunk:
    value = f"{BUDGET_CHUNKING_VERSION}:{meeting_id}:{start}:{end}:{kind}"
    identifier = f"{kind}_bp1_" + hashlib.sha256(value.encode()).hexdigest()[:24]
    return _chunk(meeting_id, transcript, start, end, ordinal, segments, kind).model_copy(
        update={"chunk_id": identifier, "chunking_version": BUDGET_CHUNKING_VERSION})


def build_budgeted_source_hierarchy(
    meeting_id: str, transcript: str, *, config: RefinedSemanticChunkingConfig,
    segments: list[TranscriptSegment], embedder: Any = None, context_budget: int = 6000,
    top_k: int = 6, coarse_hierarchy: ChunkHierarchy | None = None,
) -> ChunkHierarchy:
    """Build bounded semantic passages inside immutable source semantic regions."""
    if not isinstance(config, RefinedSemanticChunkingConfig) or config.parent_strategy != "topic":
        raise ValueError("budgeted source hierarchy requires a refined topic-parent configuration")
    passage_config = budget_config(config, context_budget, top_k)
    coarse = coarse_hierarchy or build_source_refined_hierarchy(
        meeting_id, transcript, config=config, segments=segments, embedder=embedder)
    if coarse.transcript != transcript or coarse.config != config:
        raise ValueError("coarse hierarchy must match the exact source and logical-region configuration")
    if any(parent.meeting_id != meeting_id for parent in coarse.parents):
        raise ValueError("coarse hierarchy belongs to another meeting")
    turns, source_segments = _structure(transcript, list(segments))
    source_edges = [right.start for left, right in zip(turns, turns[1:], strict=False)
                    if left.region != right.region]
    cursor = 0
    for parent in coarse.parents:
        expected = _chunk(meeting_id, transcript, parent.char_start, parent.char_end,
                          parent.ordinal, source_segments, "p")
        if (parent.char_start != cursor or parent.text != transcript[parent.char_start:parent.char_end]
                or parent.segments != expected.segments
                or any(parent.char_start < edge < parent.char_end for edge in source_edges)):
            raise ValueError("coarse parents must partition the same exact source metadata regions")
        cursor = parent.char_end
    if cursor != len(transcript):
        raise ValueError("coarse parents must cover the full transcript")
    similarity = _Similarity(passage_config, embedder)
    diagnostics: dict[str, Any] = {
        "version": BUDGET_CHUNKING_VERSION, "semantic_backend": config.semantic_backend,
        "parent_algorithm": "budget-derived-source-passage-dp-v1",
        "budget_rule": "target=context_budget//top_k; maximum=min(logical_cap,target+target//2)",
        "context_budget": context_budget, "top_k": top_k,
        "logical_region_config": asdict(config), "passage_config": asdict(passage_config),
        "logical_region_count": len(coarse.parents),
        "explicit_topic_boundaries": coarse.diagnostics["explicit_topic_boundaries"],
        "inferred_topic_boundaries": 0, "parent_cap_splits": 0,
        "parent_atomic_cap_splits": 0, "child_cap_splits": 0,
        "parent_minimum_relaxed_regions": 0, "parent_undersized_segments": 0,
        "parent_objective": 0.0, "context_unit_count": 0,
        "soft_dependency_edge_count": 0, "fine_boundary_candidate_count": 0, "overlap_turns": 0,
    }
    spans, details = [], []
    for region in coarse.parents:
        atoms = _atoms(transcript, turns, region.char_start, region.char_end,
                       passage_config.max_parent_chars, diagnostics)
        rewards, candidates = _boundary_evidence(transcript, atoms, source_segments,
                                                passage_config, similarity, diagnostics)
        partition = _partition_boundaries(atoms, rewards, passage_config, diagnostics)
        spans.extend(partition)
        details.extend(candidates)
        diagnostics["inferred_topic_boundaries"] += len(partition) - 1
    parents = [_budget_chunk(meeting_id, transcript, start, end, i, source_segments, "p")
               for i, (start, end) in enumerate(spans)]
    children = []
    for parent in parents:
        for turn in turns:
            low, high = max(parent.char_start, turn.start), min(parent.char_end, turn.end)
            if low < high:
                for start, end in _child_spans(transcript, low, high, passage_config, similarity, diagnostics):
                    child = _budget_chunk(meeting_id, transcript, start, end, len(children), source_segments, "c")
                    children.append(child.model_copy(update={"parent_id": parent.chunk_id}))
    selected = {start for start, _ in spans[1:]}
    diagnostics.update({
        "child_count": len(children), "parent_count": len(parents), "source_characters": len(transcript),
        "children_crossing_parent_boundaries": 0,
        "canonical_topic_spans": [{"char_start": start, "char_end": end} for start, end in spans],
        "logical_region_spans": [{"char_start": p.char_start, "char_end": p.char_end} for p in coarse.parents],
        "selected_boundary_evidence": [row for row in details if row["char_start"] in selected],
    })
    return ChunkHierarchy(children=children, parents=parents, transcript=transcript,
                          config=passage_config, diagnostics=diagnostics)


def matched_coarse_parent_view(fine: ChunkHierarchy, coarse: ChunkHierarchy) -> ChunkHierarchy:
    """Return the same indexed fine children through their containing coarse parents.

    Only parent_id changes on a child, which is excluded from its index identity.
    This control makes the matched-coarse versus fine-passage comparison a pure
    return-granularity ablation, with identical candidates and ranking required.
    """
    if fine.transcript != coarse.transcript:
        raise ValueError("matched parent views must share the identical transcript")
    children = []
    for child in fine.children:
        containing = [p for p in coarse.parents if p.char_start <= child.char_start < child.char_end <= p.char_end]
        if len(containing) != 1 or containing[0].meeting_id != child.meeting_id:
            raise ValueError("every fine child must have exactly one containing coarse parent")
        children.append(child.model_copy(update={"parent_id": containing[0].chunk_id}))
    return ChunkHierarchy(children=children, parents=coarse.parents.copy(), transcript=fine.transcript,
        config=coarse.config, diagnostics={**coarse.diagnostics,
            "version": "matched-coarse-fine-children-v1", "child_count": len(children),
            "children_crossing_parent_boundaries": 0, "return_view": "coarse parents over exact budget-passage children"})


def budgetize_hierarchy(
    base_hierarchy: ChunkHierarchy, *, config: RefinedSemanticChunkingConfig,
    embedder: Any = None, context_budget: int = 6000, top_k: int = 6,
) -> tuple[ChunkHierarchy, ChunkHierarchy, dict]:
    """Budget-refine any lossless topic hierarchy, including unmarked meetings.

    Metadata is reconstructed from the authoritative parent partition. These
    are existing exact source annotations, with their original observed times;
    no source chapter labels are required or manufactured.
    """
    identifiers = {chunk.meeting_id for chunk in base_hierarchy.parents + base_hierarchy.children}
    if len(identifiers) > 1:
        raise ValueError("a budgeted hierarchy must belong to one meeting")
    identifier = next(iter(identifiers), "")
    segments = [segment for parent in base_hierarchy.parents for segment in parent.segments]
    fine = build_budgeted_source_hierarchy(identifier, base_hierarchy.transcript, config=config,
        segments=segments, embedder=embedder, context_budget=context_budget, top_k=top_k,
        coarse_hierarchy=base_hierarchy)
    matched = matched_coarse_parent_view(fine, base_hierarchy)
    return fine, matched, fine.diagnostics.copy()
