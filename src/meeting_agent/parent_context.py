"""Expand ranked children to source parents under a strict, deduplicated budget."""

from meeting_agent.chunking import ChunkHierarchy, slice_chunk
from meeting_agent.retrieval import _fusion_tokens, _source_window
from meeting_agent.schemas import Chunk


def _uncovered(start: int, end: int, selected: list[Chunk]) -> list[tuple[int, int]]:
    spans = [(start, end)]
    for chunk in selected:
        remainder = []
        for low, high in spans:
            if chunk.char_end <= low or chunk.char_start >= high:
                remainder.append((low, high))
            else:
                if low < chunk.char_start:
                    remainder.append((low, chunk.char_start))
                if chunk.char_end < high:
                    remainder.append((chunk.char_end, high))
        spans = remainder
    return spans


def _around_hit(parent: Chunk, child: Chunk, question: str, budget: int) -> Chunk:
    """Crop around a retrieved child, never blindly take a parent's prefix."""
    low = max(parent.char_start, child.char_start)
    high = min(parent.char_end, child.char_end)
    if high - low > budget:
        anchor = slice_chunk(child, low, high)
        match = _source_window(anchor, set(_fusion_tokens(question)), budget, prefer_late=False)
        if match is not None:
            return slice_chunk(parent, match.char_start, match.char_end)
        high = low + budget
    spare = budget - (high - low)
    low = max(parent.char_start, low - spare // 2)
    high = min(parent.char_end, low + budget)
    low = max(parent.char_start, high - budget)
    # Avoid cutting inside a CRLF pair. Source coordinates remain authoritative.
    relative_low, relative_high = low - parent.char_start, high - parent.char_start
    if relative_low > 0 and parent.text[relative_low - 1:relative_low + 1] == "\r\n":
        low += 1
    if 0 < relative_high < len(parent.text) and parent.text[relative_high - 1:relative_high + 1] == "\r\n":
        high -= 1
    return slice_chunk(parent, low, high)


def pack_parent_context(hierarchy: ChunkHierarchy, candidates: list[dict], question: str, *,
                        top_k: int = 6, max_chars: int = 6000) -> tuple[list[Chunk], dict]:
    """Keep flat hits separate; topic parents and overlapping windows share this cap.

    Only return granularity changes across the flat/topic comparison. There are no
    temporal neighbors, query rewrites or rank changes hidden in this packer.
    Topic safety cuts may intersect a turn child; expand every intersecting parent.
    """
    if top_k < 1 or max_chars < 1:
        raise ValueError("context limits must be positive")
    by_id = {chunk.chunk_id: chunk for chunk in hierarchy.children}
    if len(by_id) != len(hierarchy.children) or any(row["chunk_id"] not in by_id for row in candidates):
        raise ValueError("candidates must reference authoritative children")
    if len({chunk.meeting_id for chunk in [*hierarchy.children, *hierarchy.parents]}) > 1:
        raise ValueError("one scoped meeting required")
    parents_by_id = {parent.chunk_id: parent for parent in hierarchy.parents}
    selected: list[Chunk] = []
    details: list[dict] = []
    remaining = max_chars
    attempted: set[str] = set()
    for row in candidates:
        child = by_id[row["chunk_id"]]
        if hierarchy.config.parent_strategy == "flat":
            parents = [child]
        elif hierarchy.config.parent_strategy == "window":
            parents = [parents_by_id[child.parent_id]]
        else:
            parents = [parent for parent in hierarchy.parents
                       if parent.char_start < child.char_end and parent.char_end > child.char_start]
        for parent in parents:
            if remaining <= 0 or len(selected) >= top_k:
                break
            if parent.chunk_id in attempted:
                continue
            attempted.add(parent.chunk_id)
            spans = _uncovered(parent.char_start, parent.char_end, selected)
            # Rank uncovered parts containing the hit before contextual leftovers.
            spans.sort(key=lambda span: (not (span[0] < child.char_end and span[1] > child.char_start), span[0]))
            for low, high in spans:
                if remaining <= 0 or len(selected) >= top_k:
                    break
                chunk = slice_chunk(parent, low, high)
                cropped = high - low > remaining
                if cropped:
                    if low >= child.char_end or high <= child.char_start:
                        continue
                    chunk = _around_hit(chunk, child, question, remaining)
                if not chunk.text.strip():
                    continue
                selected.append(chunk)
                remaining -= len(chunk.text)
                details.append({
                    "chunk_id": chunk.chunk_id, "char_start": chunk.char_start,
                    "char_end": chunk.char_end, "anchor_chunk_id": child.chunk_id,
                    "parent_ids": [parent.chunk_id], "cropped": cropped,
                    "parent_char_start": parent.char_start, "parent_char_end": parent.char_end,
                })
    ranked_ids = list(dict.fromkeys(row["chunk_id"] for row in candidates))
    for item in details:
        # A shared parent may contain several ranked hits even when it was
        # already selected by the first one. Keep all actual supporting spans
        # in candidate order, with the crop/selection anchor recorded separately.
        item["source_chunk_ids"] = [chunk_id for chunk_id in ranked_ids
                                    if by_id[chunk_id].char_start < item["char_end"]
                                    and by_id[chunk_id].char_end > item["char_start"]]
    return selected, {
        "packer_version": "parent-context-v1", "temporal_intent": False,
        "context_chars": max_chars - remaining, "top_k": top_k, "max_chars": max_chars,
        "selected": details, "cropped_context_count": sum(item["cropped"] for item in details),
        "source_ordinals": [by_id[item["anchor_chunk_id"]].ordinal for item in details],
    }
