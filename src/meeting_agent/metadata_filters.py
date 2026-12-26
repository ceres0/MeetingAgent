"""Exact retrieval constraints over authoritative transcript metadata.

Filters select matching children before ranking. A returned parent may include
other participants or timestamps because it supplies the surrounding discussion.
"""

from __future__ import annotations

from meeting_agent.schemas import Chunk, RetrievalFilters, TranscriptSegment


def _matches(metadata: Chunk | TranscriptSegment, filters: RetrievalFilters) -> bool:
    if filters.speaker is not None:
        speakers = getattr(metadata, "speakers", [])
        if metadata.speaker != filters.speaker and filters.speaker not in speakers:
            return False
    if filters.topic is not None and metadata.topic != filters.topic:
        return False
    if filters.timestamp_start is not None or filters.timestamp_end is not None:
        start = metadata.timestamp_start
        if start is None:
            return False
        end = metadata.timestamp_end if metadata.timestamp_end is not None else start
        if filters.timestamp_start is not None and end < filters.timestamp_start:
            return False
        if filters.timestamp_end is not None and start > filters.timestamp_end:
            return False
    return True


def filter_chunks(chunks: list[Chunk], filters: RetrievalFilters | None) -> list[Chunk]:
    """Preserve source order and require all conditions on one source segment.

    Segment-free legacy chunks use their available chunk metadata. Missing
    metadata never satisfies a requested constraint. Exact speaker/topic values
    are supplied explicitly; this layer does not infer filters from questions.
    """
    if filters is None:
        return chunks
    return [chunk for chunk in chunks
            if any(_matches(segment, filters) for segment in (chunk.segments or [chunk]))]
