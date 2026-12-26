"""Refine source chapters into containing, semantically bounded return parents.

Human topic marks are hard outer boundaries, not an instruction to return an
entire chapter. The already calibrated v3.1 source-only paragraph objective runs
inside each region. All calculations retain full-transcript coordinates and
original metadata; no query, answer, or proportional time interpolation enters.
"""

from __future__ import annotations

import hashlib
from typing import Any

from meeting_agent.chunking import ChunkHierarchy, _chunk, _Similarity, _structure
from meeting_agent.refined_semantic_chunking import (
    RefinedSemanticChunkingConfig,
    _boundary_evidence,
    _partition_boundaries,
)
from meeting_agent.schemas import Chunk, TranscriptSegment
from meeting_agent.semantic_chunking import _atoms, _child_spans

SOURCE_REFINED_VERSION = "source-topic-semantic-paragraph-v3.1"


def _source_chunk(meeting_id: str, transcript: str, start: int, end: int, ordinal: int,
                  segments: list[TranscriptSegment], kind: str) -> Chunk:
    value = f"{SOURCE_REFINED_VERSION}:{meeting_id}:{start}:{end}:{kind}"
    identifier = f"{kind}_sr31_" + hashlib.sha256(value.encode()).hexdigest()[:24]
    return _chunk(meeting_id, transcript, start, end, ordinal, segments, kind).model_copy(
        update={"chunk_id": identifier, "chunking_version": SOURCE_REFINED_VERSION})


def build_source_refined_hierarchy(
    meeting_id: str, transcript: str, *, config: RefinedSemanticChunkingConfig,
    segments: list[TranscriptSegment], embedder: Any = None,
) -> ChunkHierarchy:
    """Keep explicit chapter edges and subdivide their interiors semantically.

    A parent never spans two explicit regions. Children are generated only after
    parent edges are final, from parent/turn intersections, guaranteeing exactly
    one containing parent even inside a long single-speaker turn or a cap split.
    """
    if not isinstance(config, RefinedSemanticChunkingConfig):
        raise TypeError("config must be a RefinedSemanticChunkingConfig")
    if config.parent_strategy != "topic":
        raise ValueError("source-refined hierarchy requires topic parents")
    similarity = _Similarity(config, embedder)
    turns, source_segments = _structure(transcript, list(segments))
    diagnostics: dict[str, Any] = {
        "version": SOURCE_REFINED_VERSION, "semantic_backend": config.semantic_backend,
        "semantic_backend_description": "source chapters with v3.1 multiscale semantic paragraph refinement",
        "parent_algorithm": "hard-source-region-fine-multiscale-boundary-dp-v1",
        "turn_count": len(turns), "explicit_topic_boundaries": 0,
        "inferred_topic_boundaries": 0, "parent_cap_splits": 0,
        "parent_atomic_cap_splits": 0, "child_cap_splits": 0,
        "parent_minimum_relaxed_regions": 0, "parent_undersized_segments": 0,
        "parent_objective": 0.0, "context_unit_count": 0,
        "soft_dependency_edge_count": 0, "fine_boundary_candidate_count": 0,
        "dialogue_boundary_policy": "soft-source-discourse-cues-v3.1", "overlap_turns": 0,
    }
    regions: list[list] = []
    for turn in turns:
        if regions and regions[-1][-1].region == turn.region:
            regions[-1].append(turn)
        else:
            regions.append([turn])
    diagnostics["explicit_topic_boundaries"] = max(0, len(regions) - 1)
    parent_spans, boundary_details, chapters = [], [], []
    for region in regions:
        start, end = region[0].start, region[-1].end
        # Deliberately run the same objective for labeled and unlabeled regions.
        # The region's source label survives unchanged on all returned chunks.
        atoms = _atoms(transcript, region, start, end, config.max_parent_chars, diagnostics)
        rewards, details = _boundary_evidence(transcript, atoms, source_segments, config, similarity, diagnostics)
        spans = _partition_boundaries(atoms, rewards, config, diagnostics)
        parent_spans.extend(spans)
        boundary_details.extend(details)
        diagnostics["inferred_topic_boundaries"] += len(spans) - 1
        chapters.append({"char_start": start, "char_end": end, "topic": region[0].topic,
                         "parent_count": len(spans)})
    parents = [_source_chunk(meeting_id, transcript, start, end, i, source_segments, "p")
               for i, (start, end) in enumerate(parent_spans)]
    children = []
    for parent in parents:
        for turn in turns:
            low, high = max(parent.char_start, turn.start), min(parent.char_end, turn.end)
            if low >= high:
                continue
            for start, end in _child_spans(transcript, low, high, config, similarity, diagnostics):
                child = _source_chunk(meeting_id, transcript, start, end, len(children), source_segments, "c")
                if not parent.char_start <= start < end <= parent.char_end:
                    raise RuntimeError("source-refined parent must contain its child")
                children.append(child.model_copy(update={"parent_id": parent.chunk_id}))
    selected_boundaries = {start for start, _ in parent_spans[1:]}
    diagnostics.update({
        "child_count": len(children), "parent_count": len(parents),
        "source_characters": len(transcript), "children_crossing_parent_boundaries": 0,
        "source_chapters": chapters,
        "canonical_topic_spans": [{"char_start": start, "char_end": end} for start, end in parent_spans],
        "selected_boundary_evidence": [row for row in boundary_details if row["char_start"] in selected_boundaries],
        "embedded_or_tokenized_context_count": len(similarity.vectors),
    })
    return ChunkHierarchy(children=children, parents=parents, diagnostics=diagnostics,
                          transcript=transcript, config=config)
