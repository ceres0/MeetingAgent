"""Source-preserving hierarchy integration and optional dependency return views."""

import hashlib
from dataclasses import replace

from meeting_agent.chunk_context import choose_parent_overlap
from meeting_agent.chunking import ChunkHierarchy, _chunk, _clip_segments, _merge_segments
from meeting_agent.refined_semantic_chunking import (
    RefinedSemanticChunkingConfig,
    build_refined_semantic_hierarchy,
)
from meeting_agent.schemas import Chunk
from meeting_agent.semantic_chunking import SemanticChunkingConfig, build_semantic_hierarchy
from meeting_agent.source_topic_chunking import build_source_refined_hierarchy


def semantic_hierarchy_from_chunks(chunks: list[Chunk], *, config: SemanticChunkingConfig,
                                   embedder=None, refine_source_topics: bool = False) -> ChunkHierarchy:
    """Reconstruct source only, never use prior search text as new transcript."""
    builder = build_refined_semantic_hierarchy if isinstance(config, RefinedSemanticChunkingConfig) else build_semantic_hierarchy
    if refine_source_topics:
        if not isinstance(config, RefinedSemanticChunkingConfig):
            raise ValueError("source-topic refinement requires the v3.1 engine")
        builder = build_source_refined_hierarchy
    if not chunks:
        return builder("", "", config=config, segments=[], embedder=embedder)
    ordered = sorted(chunks, key=lambda chunk: chunk.char_start)
    meeting_id, cursor = ordered[0].meeting_id, 0
    source_segments = []
    for chunk in ordered:
        if (chunk.meeting_id != meeting_id or chunk.char_start != cursor
                or chunk.char_end - chunk.char_start != len(chunk.text)):
            raise ValueError("v3 input requires a complete scoped source partition")
        source_segments.extend(_clip_segments(chunk.segments, chunk.char_start, chunk.char_end))
        cursor = chunk.char_end
    return builder(meeting_id, "".join(chunk.text for chunk in ordered), config=config,
                   segments=_merge_segments(source_segments), embedder=embedder)


def apply_dependency_overlap(hierarchy: ChunkHierarchy, *, max_context_chars: int = 400) -> tuple[ChunkHierarchy, dict]:
    """Extend one side only when a source dependency warrants it, under parent cap.

    The canonical partition stays in diagnostics. Child body/identity/search
    representation stay unchanged; only the return-view parent mapping changes.
    """
    if type(max_context_chars) is not int or max_context_chars < 0:
        raise ValueError("context budget must be nonnegative")
    diagnostics = {"policy": "source-dependency-overlap-v1", "max_context_chars": max_context_chars,
                   "expanded_parent_count": 0, "added_source_characters": 0,
                   "skipped_for_parent_cap": 0, "views": []}
    if hierarchy.config.parent_strategy != "topic":
        diagnostics["skipped_reason"] = "canonical_topic_parents_required"
        return hierarchy, diagnostics
    cursor = 0
    for parent in hierarchy.parents:
        if parent.char_start != cursor or parent.text != hierarchy.transcript[parent.char_start:parent.char_end]:
            raise ValueError("dependency overlap requires a complete canonical source partition")
        cursor = parent.char_end
    if cursor != len(hierarchy.transcript):
        raise ValueError("canonical parents must cover the complete source")
    source_segments = _merge_segments([segment for child in hierarchy.children for segment in child.segments])
    parents, mapping = [], {}
    for parent in hierarchy.parents:
        proposal = choose_parent_overlap(parent, hierarchy.parents, source_segments, hierarchy.transcript,
                                         max_context_chars=max_context_chars)
        start = proposal.left_span.char_start if proposal.left_span else parent.char_start
        end = proposal.right_span.char_end if proposal.right_span else parent.char_end
        added = (parent.char_start - start) + (end - parent.char_end)
        if added > max_context_chars or end - start > hierarchy.config.max_parent_chars:
            diagnostics["skipped_for_parent_cap"] += 1
            start, end, added = parent.char_start, parent.char_end, 0
        view = parent
        if added:
            view = _chunk(parent.meeting_id, hierarchy.transcript, start, end, parent.ordinal, source_segments, "p")
            identifier = hashlib.sha256(f"dependency-view-v1:{parent.chunk_id}:{start}:{end}".encode()).hexdigest()[:24]
            view = view.model_copy(update={"chunk_id": "p_" + identifier, "chunking_version": parent.chunking_version})
            diagnostics["expanded_parent_count"] += 1
            diagnostics["added_source_characters"] += added
        parents.append(view)
        mapping[parent.chunk_id] = view.chunk_id
        diagnostics["views"].append({"canonical_parent_id": parent.chunk_id,
            "canonical_span": [parent.char_start, parent.char_end], "return_parent_id": view.chunk_id,
            "return_span": [view.char_start, view.char_end], "reason": proposal.reason if added else None})
    children = [child.model_copy(update={"parent_id": mapping.get(child.parent_id, child.parent_id)})
                for child in hierarchy.children]
    return replace(hierarchy, parents=parents, children=children,
                   diagnostics={**hierarchy.diagnostics, "dependency_overlap": diagnostics}), diagnostics
