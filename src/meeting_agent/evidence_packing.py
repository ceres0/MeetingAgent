"""Query-aware, source-only evidence selection under fixed context budgets.

The versioned parent packer remains an experimental baseline. This packer offers
whole discussions and bounded local question/answer windows to a small beam
search. Lexical coverage is a heuristic, never an entailment or answer score.
No reference answer, evaluation case identifier, or external source is accepted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from meeting_agent.chunking import (
    ChunkHierarchy,
    _chunk,
    _merge_segments,
    slice_chunk,
)
from meeting_agent.parent_context import _around_hit
from meeting_agent.retrieval import _TEMPORAL_QUESTION, _fusion_tokens, _independent_rankings
from meeting_agent.schemas import Chunk

PACKER_VERSION = "source-evidence-coverage-v1"
_BEAM_WIDTH = 32
Span = tuple[int, int]


def _coalesce(spans: list[Span] | tuple[Span, ...]) -> tuple[Span, ...]:
    result: list[Span] = []
    for start, end in sorted(spans):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return tuple(result)


def _size(spans: tuple[Span, ...]) -> int:
    return sum(end - start for start, end in spans)


def _contains(spans: tuple[Span, ...], start: int, end: int) -> bool:
    return any(low <= start and high >= end for low, high in spans)


def _subtract(start: int, end: int, selected: tuple[Span, ...]) -> list[Span]:
    remaining = [(start, end)]
    for low, high in selected:
        remaining = [piece for a, b in remaining for piece in (
            [(a, b)] if high <= a or low >= b else
            ([(a, low)] if a < low else []) + ([(high, b)] if high < b else [])
        )]
    return remaining


def _validate(hierarchy: ChunkHierarchy, candidates: list[dict]) -> dict[str, Chunk]:
    children = {child.chunk_id: child for child in hierarchy.children}
    parents = {parent.chunk_id: parent for parent in hierarchy.parents}
    if (len(children) != len(hierarchy.children)
            or any(not isinstance(row, dict) or row.get("chunk_id") not in children
                   for row in candidates)):
        raise ValueError("candidates must reference unique authoritative children")
    source = [*hierarchy.children, *hierarchy.parents]
    meetings = {chunk.meeting_id for chunk in source}
    if len(meetings) > 1:
        raise ValueError("one scoped meeting required")
    if any(row.get("meeting_id", next(iter(meetings), None)) not in meetings for row in candidates):
        raise ValueError("candidate crosses scoped meeting")
    for chunk in source:
        if (not 0 <= chunk.char_start < chunk.char_end <= len(hierarchy.transcript)
                or hierarchy.transcript[chunk.char_start:chunk.char_end] != chunk.text):
            raise ValueError("chunks must match authoritative source coordinates")
        if any(not chunk.char_start <= segment.char_start < segment.char_end <= chunk.char_end
               for segment in chunk.segments):
            raise ValueError("metadata must remain within authoritative source coordinates")
    # Fixed windows can intentionally share one ID when they cover the same
    # source span. An ID reused for a different range is not authoritative.
    if any((parent.char_start, parent.char_end) != (
            parents[parent.chunk_id].char_start, parents[parent.chunk_id].char_end)
           for parent in hierarchy.parents):
        raise ValueError("parent identifiers must name one authoritative source span")
    cursor = 0
    for child in sorted(hierarchy.children, key=lambda item: item.char_start):
        if child.char_start != cursor:
            raise ValueError("children must form a complete authoritative source partition")
        cursor = child.char_end
    if cursor != len(hierarchy.transcript):
        raise ValueError("children must form a complete authoritative source partition")
    if hierarchy.config.parent_strategy == "window" and any(
            child.parent_id not in parents for child in hierarchy.children):
        raise ValueError("window children require authoritative parents")
    return children


def _parents(hierarchy: ChunkHierarchy, child: Chunk) -> list[Chunk]:
    if hierarchy.config.parent_strategy == "flat":
        return [child]
    if hierarchy.config.parent_strategy == "window":
        return [parent for parent in hierarchy.parents if parent.chunk_id == child.parent_id]
    return [parent for parent in hierarchy.parents
            if parent.char_start < child.char_end and parent.char_end > child.char_start]


def _coalesced_selection(hierarchy: ChunkHierarchy, hits: list[Chunk], question: str,
                         top_k: int, max_chars: int) -> tuple[Span, ...]:
    """Original rank-first assembly, changing only overlap/adjacency counting."""
    selected: tuple[Span, ...] = ()
    attempted: set[str] = set()
    for child in hits:
        for parent in _parents(hierarchy, child):
            if parent.chunk_id in attempted:
                continue
            attempted.add(parent.chunk_id)
            pieces = _subtract(parent.char_start, parent.char_end, selected)
            pieces.sort(key=lambda span: (not (span[0] < child.char_end and span[1] > child.char_start), span[0]))
            for low, high in pieces:
                budget = max_chars - _size(selected)
                if budget < 4:
                    break
                if high - low > budget:
                    if low >= child.char_end or high <= child.char_start:
                        continue
                    cropped = _around_hit(slice_chunk(parent, low, high), child, question, budget)
                    low, high = cropped.char_start, cropped.char_end
                proposal = _coalesce([*selected, (low, high)])
                if len(proposal) <= top_k and hierarchy.transcript[low:high].strip():
                    selected = proposal
    return selected


def _local_window(hierarchy: ChunkHierarchy, parent: Chunk, hit: Chunk,
                  question: str, maximum: int) -> Span:
    """Keep the hit and complete neighboring turns when they fit.

    A preceding turn supplies referents/questions; a following turn supplies a
    response or explanation. Source annotations are preferred to child cuts so
    semantic children from one long turn do not masquerade as multiple speakers.
    The fallback is a verbatim source window for an overlong turn, never a summary.
    """
    start, end = max(parent.char_start, hit.char_start), min(parent.char_end, hit.char_end)
    segments = parent.segments
    touching = [index for index, segment in enumerate(segments)
                if segment.char_start < end and segment.char_end > start]
    if touching:
        low, high = touching[0], touching[-1]
        whole_start = max(parent.char_start, segments[low].char_start)
        whole_end = min(parent.char_end, segments[high].char_end)
        if whole_end - whole_start <= maximum:
            start, end = whole_start, whole_end
        # Preserve up to two turns on each side, alternating around the anchor.
        for distance in (1, 2):
            for index in (low - distance, high + distance):
                if 0 <= index < len(segments):
                    proposed = (min(start, max(parent.char_start, segments[index].char_start)),
                                max(end, min(parent.char_end, segments[index].char_end)))
                    if proposed[1] - proposed[0] <= maximum:
                        start, end = proposed
    if end - start > maximum:
        anchor = slice_chunk(parent, max(parent.char_start, hit.char_start),
                             min(parent.char_end, hit.char_end))
        cropped = _around_hit(parent, anchor, question, maximum)
        start, end = cropped.char_start, cropped.char_end
    return start, end


@dataclass(frozen=True)
class _State:
    spans: tuple[Span, ...]
    score: float


def _coverage_selection(hierarchy: ChunkHierarchy, hits: list[Chunk], question: str,
                        aspects: list[str], temporal: bool, top_k: int,
                        max_chars: int) -> tuple[tuple[Span, ...], dict]:
    groups: dict[str, tuple[Chunk, list[Chunk]]] = {}
    for hit in hits:
        for parent in _parents(hierarchy, hit):
            groups.setdefault(parent.chunk_id, (parent, []))[1].append(hit)
    query_sets = [set(_fusion_tokens(aspect)) for aspect in aspects or [question]]
    query_sets = [terms for terms in query_sets if terms]
    terms = set().union(*query_sets) if query_sets else set()
    parent_terms = {key: set(_fusion_tokens(parent.text)) & terms
                    for key, (parent, _) in groups.items()}
    # Terms occurring in every candidate discussion add less discriminating value.
    weights = {term: 1 + math.log((1 + len(groups)) / (1 + sum(
        term in tokens for tokens in parent_terms.values()))) for term in terms}
    ranks = {hit.chunk_id: 1 / math.log2(rank + 2) for rank, hit in enumerate(hits)}
    temporal_hits: list[Chunk] = []
    if temporal and hits:
        # Re-rank only the supplied candidate pool by the original question.
        # Filtering and candidate recall therefore remain outside this function.
        original = _independent_rankings(hits, [question])[0]
        shortlist = original[:max(3, top_k)]
        if shortlist:
            temporal_hits = [max(shortlist, key=lambda hit: hit.char_start)]
            earliest = min(shortlist, key=lambda hit: hit.char_start)
            if earliest.chunk_id != temporal_hits[0].chunk_id:
                temporal_hits.append(earliest)
    local_cap = min(max_chars, max(1200, max_chars // 2))
    local = {(parent.chunk_id, hit.chunk_id): _local_window(
        hierarchy, parent, hit, question, local_cap)
        for parent, group_hits in groups.values() for hit in group_hits}
    token_cache: dict[Span, set[str]] = {}
    score_cache: dict[tuple[Span, ...], float] = {}

    def score(spans: tuple[Span, ...]) -> float:
        if spans in score_cache:
            return score_cache[spans]
        covered_terms: set[str] = set()
        for span in spans:
            if span not in token_cache:
                token_cache[span] = set(_fusion_tokens(hierarchy.transcript[span[0]:span[1]])) & terms
            covered_terms.update(token_cache[span])
        aspect_score = sum(sum(weights[token] for token in query & covered_terms)
                           / sum(weights[token] for token in query) for query in query_sets)
        value = 2 * aspect_score / max(1, len(query_sets))
        # Rank support is sublinear; many repeated hits cannot grow linearly.
        hit_support = sum(ranks[hit.chunk_id] for hit in hits
                          if _contains(spans, hit.char_start, hit.char_end))
        value += math.sqrt(hit_support)
        # Retaining a complete discussion earns an explicit context bonus. This
        # prevents the optimizer from treating a matched sentence as sufficient.
        for parent, group_hits in groups.values():
            if _contains(spans, parent.char_start, parent.char_end):
                value += 0.5 * max(ranks[hit.chunk_id] for hit in group_hits)
        for hit in temporal_hits:
            if _contains(spans, hit.char_start, hit.char_end):
                value += 1.25
        score_cache[spans] = value
        return value

    beam = [_State((), 0.0)]
    alternatives = 0
    for parent, group_hits in groups.values():
        windows = list(dict.fromkeys(local[(parent.chunk_id, hit.chunk_id)] for hit in group_hits))
        options = {((parent.char_start, parent.char_end),), _coalesce(windows)}
        options.update((window,) for window in windows)
        # Prefix bundles retain multiple hits before any first-hit crop decision.
        options.update(_coalesce(windows[:count]) for count in range(2, len(windows)))
        options = {option for option in options if _size(option) <= max_chars}
        alternatives += len(options)
        expanded = {state.spans: state for state in beam}
        for state in beam:
            for option in sorted(options):
                proposal = _coalesce([*state.spans, *option])
                if len(proposal) <= top_k and _size(proposal) <= max_chars:
                    expanded[proposal] = _State(proposal, score(proposal))
        beam = sorted(expanded.values(), key=lambda state: (
            -state.score, -_size(state.spans), len(state.spans), state.spans,
        ))[:_BEAM_WIDTH]
    best = beam[0]
    return best.spans, {
        "selection_utility": best.score, "beam_width": _BEAM_WIDTH,
        "parent_group_count": len(groups), "context_alternative_count": alternatives,
        "aspects": aspects or [question],
        "temporal_anchor_ids": [hit.chunk_id for hit in temporal_hits],
        "temporal_anchor_reasons": ["latest_relevant", "earlier_relevant"][:len(temporal_hits)],
        "utility_description": "lexical aspect coverage + sublinear rank support + whole-discussion bonus + relevant temporal anchors",
    }


def pack_evidence_context(hierarchy: ChunkHierarchy, candidates: list[dict], question: str, *,
                          top_k: int = 6, max_chars: int = 6000,
                          aspects: list[str] | None = None, temporal: bool = True,
                          policy: str = "coverage") -> tuple[list[Chunk], dict]:
    """Pack authoritative candidates without changing recall or source metadata.

    ``coalesced`` isolates the adjacency/count fix; ``coverage`` additionally
    chooses among whole-parent and local discussion alternatives. Zero budgets
    return no evidence. Filters constrain candidate anchors before this function;
    their surrounding source parent may contain another speaker's response.
    """
    if any(type(value) is not int or value < 0 for value in (top_k, max_chars)):
        raise ValueError("context limits must be nonnegative integers")
    if policy not in {"coalesced", "coverage"}:
        raise ValueError("unknown evidence packing policy")
    if aspects is not None and (not isinstance(aspects, list)
                               or any(not isinstance(item, str) or not item.strip() for item in aspects)):
        raise ValueError("aspects must be nonblank query strings")
    by_id = _validate(hierarchy, candidates)
    hits = [by_id[key] for key in dict.fromkeys(row["chunk_id"] for row in candidates)]
    temporal_intent = bool(temporal and policy == "coverage" and _TEMPORAL_QUESTION.search(question))
    diagnostic = {
        "packer_version": PACKER_VERSION, "packing_policy": policy,
        "temporal_intent": temporal_intent, "top_k": top_k, "max_chars": max_chars,
        "context_chars": 0, "selected": [], "source_ordinals": [],
        "source_chunk_count": 0, "cropped_context_count": 0,
    }
    # Fewer than four characters cannot form a citation in the shared contract;
    # skipping also avoids a crop consisting of only half a CRLF pair.
    if not hits or not top_k or max_chars < 4:
        return [], diagnostic
    if policy == "coalesced":
        spans = _coalesced_selection(hierarchy, hits, question, top_k, max_chars)
    else:
        spans, selection = _coverage_selection(hierarchy, hits, question,
                                               aspects or [], temporal_intent, top_k, max_chars)
        diagnostic.update(selection)
    # Metadata comes from the complete child partition, not whichever overlapping
    # parent happened to be visited first. Noncontiguous excerpts stay separate.
    segments = _merge_segments([segment for child in sorted(hierarchy.children, key=lambda item: item.char_start)
                                for segment in child.segments])
    selected: list[Chunk] = []
    source_ids: set[str] = set()
    for start, end in spans:
        if not hierarchy.transcript[start:end].strip():
            continue
        sources = [hit for hit in hits if hit.char_start < end and hit.char_end > start]
        if not sources:
            continue
        anchor = sources[0]
        chunk = _chunk(anchor.meeting_id, hierarchy.transcript, start, end,
                       anchor.ordinal, segments, "e")
        selected.append(chunk)
        parents = {parent.chunk_id: parent for hit in sources for parent in _parents(hierarchy, hit)
                   if parent.char_start < end and parent.char_end > start}
        cropped = any(not start <= parent.char_start < parent.char_end <= end for parent in parents.values())
        diagnostic["selected"].append({
            "chunk_id": chunk.chunk_id, "char_start": start, "char_end": end,
            "anchor_chunk_id": anchor.chunk_id, "source_chunk_ids": [hit.chunk_id for hit in sources],
            "parent_ids": list(parents), "cropped": cropped,
            "parent_char_start": min(parent.char_start for parent in parents.values()),
            "parent_char_end": max(parent.char_end for parent in parents.values()),
        })
        source_ids.update(hit.chunk_id for hit in sources)
    diagnostic.update({
        "context_chars": sum(len(chunk.text) for chunk in selected),
        "cropped_context_count": sum(item["cropped"] for item in diagnostic["selected"]),
        "source_ordinals": [hit.ordinal for hit in hits if hit.chunk_id in source_ids],
        "source_chunk_count": len(source_ids),
    })
    return selected, diagnostic
