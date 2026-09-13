"""Deterministic, local lexical retrieval with explicit evidence budgets.

Offsets always refer to the original transcript, never normalized search text.
BM25 is a deliberately inspectable baseline: lexical overlap is not entailment.
"""

import hashlib
import math
import re
from collections import Counter

from meeting_agent.schemas import Chunk

MIN_SCORE = 0.20
_WORDS = re.compile(r"[a-zA-Z0-9]+(?:[_'-][a-zA-Z0-9]+)*|[\u3400-\u9fff\uf900-\ufaff]+")
_ENGLISH_STOPWORDS = frozenset({"a", "an", "and", "are", "at", "by", "for", "in", "is", "of", "on", "or", "the", "to", "was", "what", "which", "who", "with"})
_CHINESE_STOPWORDS = frozenset({"什么", "哪些", "如何", "怎么", "请问", "一下", "这个", "那个"})


def tokenize(text: str) -> list[str]:
    """Use case-folded English words and overlapping Chinese bigrams."""
    tokens: list[str] = []
    for match in _WORDS.finditer(text):
        word = match.group().lower()
        if "\u3400" <= word[0] <= "\ufaff":
            grams = [word] if len(word) == 1 else [word[i:i + 2] for i in range(len(word) - 1)]
            tokens.extend(gram for gram in grams if gram not in _CHINESE_STOPWORDS)
        elif word not in _ENGLISH_STOPWORDS:
            tokens.append(word)
    return tokens


def chunk_transcript(meeting_id: str, transcript: str, *, max_chars: int = 900) -> list[Chunk]:
    """Pack complete speaker lines within the budget; split long lines near punctuation.

    Text includes whitespace and line endings. Character offsets are zero-based,
    half-open Python character offsets; line offsets are one-based and inclusive.
    Long single speaker turns may span chunks; only the first contains the
    original speaker prefix. We never prepend invented text to a continuation.
    """
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    segments: list[tuple[int, int, int]] = []
    offset = 0
    for line_number, line in enumerate(transcript.splitlines(keepends=True), start=1):
        consumed = 0
        while consumed < len(line):
            end = min(consumed + max_chars, len(line))
            if end < len(line):
                window = line[consumed:end]
                boundaries = list(re.finditer(r"[。！？；.!?;]\s*", window))
                if boundaries and boundaries[-1].end() >= max_chars // 2:
                    end = consumed + boundaries[-1].end()
            start = offset + consumed
            stop = offset + end
            segments.append((start, stop, line_number))
            consumed = end
        offset += len(line)
    chunks: list[Chunk] = []
    current: tuple[int, int, int, int] | None = None

    def append_chunk(span: tuple[int, int, int, int]) -> None:
        start, stop, line_start, line_end = span
        identifier = hashlib.sha256(f"{meeting_id}:{start}:{stop}".encode()).hexdigest()[:24]
        chunks.append(Chunk(
            chunk_id=f"c_{identifier}", meeting_id=meeting_id,
            ordinal=len(chunks), text=transcript[start:stop],
            line_start=line_start, line_end=line_end, char_start=start, char_end=stop,
        ))

    for start, stop, line_number in segments:
        if current is not None and stop - current[0] > max_chars:
            append_chunk(current)
            current = None
        current = (start, stop, line_number, line_number) if current is None else (
            current[0], stop, current[2], line_number,
        )
    if current is not None:
        append_chunk(current)
    return chunks


def _within_budget(ranked: list[Chunk], *, top_k: int, max_chars: int) -> list[Chunk]:
    selected: list[Chunk] = []
    remaining = max_chars
    seen: set[str] = set()
    for chunk in ranked:
        if remaining <= 0 or len(selected) >= top_k:
            break
        if chunk.chunk_id in seen or not chunk.text.strip():
            continue
        seen.add(chunk.chunk_id)
        if len(chunk.text) <= remaining:
            selected.append(chunk)
            remaining -= len(chunk.text)
        else:
            text = chunk.text[:remaining]
            if text.strip():
                selected.append(chunk.model_copy(update={
                    "text": text,
                    "char_end": chunk.char_start + len(text),
                    "line_end": chunk.line_start + len(text.splitlines()) - 1,
                }))
            remaining = 0
    return selected


def retrieve(chunks: list[Chunk], queries: list[str], *, top_k: int = 6,
             max_chars: int = 6000, strategy: str = "bm25") -> list[Chunk]:
    """Rank scoped chunks, reject very low overlap, then cap count and characters.

    ``head`` uses the same count/character caps and prefix trimming, but ignores
    queries as a full-transcript truncation baseline. Callers must load chunks
    through the scoped Store; this pure function has no access to other meetings.
    The fixed minimum BM25 score is a heuristic, not a calibrated confidence.
    """
    if strategy not in {"bm25", "head"}:
        raise ValueError("strategy must be 'bm25' or 'head'")
    if top_k < 0 or max_chars < 0:
        raise ValueError("retrieval budgets cannot be negative")
    if not chunks or not top_k or not max_chars:
        return []
    if strategy == "head":
        return _within_budget(sorted(chunks, key=lambda c: c.ordinal), top_k=top_k, max_chars=max_chars)
    query_terms = set(token for query in queries for token in tokenize(query))
    if not query_terms:
        return []
    documents = [Counter(tokenize(chunk.text)) for chunk in chunks]
    lengths = [sum(document.values()) for document in documents]
    average_length = sum(lengths) / len(documents)
    if average_length == 0:
        return []
    frequencies: Counter[str] = Counter(term for document in documents for term in document)
    scored: list[tuple[float, Chunk]] = []
    k1, b = 1.5, 0.75
    for chunk, document, length in zip(chunks, documents, lengths, strict=True):
        score = 0.0
        for term in query_terms & document.keys():
            frequency = document[term]
            idf = math.log(1 + (len(documents) - frequencies[term] + 0.5) / (frequencies[term] + 0.5))
            score += idf * frequency * (k1 + 1) / (frequency + k1 * (1 - b + b * length / average_length))
        if score >= MIN_SCORE:
            scored.append((score, chunk))
    scored.sort(key=lambda item: (-item[0], item[1].ordinal, item[1].chunk_id))
    return _within_budget([chunk for _, chunk in scored], top_k=top_k, max_chars=max_chars)


FUSION_STRATEGY_VERSION = "question-rrf-temporal-v2"
_ASR_INITIALISM = re.compile(r"\b[A-Za-z](?:_[A-Za-z])+(?:_)?\b")
_LINE_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_TEMPORAL_QUESTION = re.compile(
    r"\b(?:final|finally|latest|currently|changed|change|revised|revision|overturned|superseded)\b"
    r"|\b(?:at|by|towards) the (?:close|end)\b"
    r"|最终|最后|结尾|结束时|变更|改为|调整后|撤销|最新|目前|现在", re.IGNORECASE,
)
_QUERY_SCAFFOLD = frozenset({
    "this", "that", "these", "those", "it", "its", "we", "you", "our", "your",
    "be", "been", "has", "have", "had", "do", "does", "did", "how", "when",
    "where", "why", "would", "could", "should", "can", "explain", "please",
    "meeting", "meetings", "currently", "final", "finally", "latest", "earlier",
    "initial", "initially", "new", "close", "end",
})


def _fusion_tokens(text: str) -> list[str]:
    """Search aliases only: preserve the original text and legacy BM25 behavior."""
    aliases = [match.group().replace("_", "").lower() for match in _ASR_INITIALISM.finditer(text)]
    return [term for term in tokenize(text) + aliases if term not in _QUERY_SCAFFOLD]


def _independent_rankings(chunks: list[Chunk], queries: list[str]) -> list[list[Chunk]]:
    documents = [Counter(_fusion_tokens(chunk.text)) for chunk in chunks]
    lengths = [sum(document.values()) for document in documents]
    average = sum(lengths) / len(chunks) if chunks else 0
    frequencies = Counter(term for document in documents for term in document)
    rankings: list[list[Chunk]] = []
    for query in queries:
        terms = set(_fusion_tokens(query))
        scored = []
        for chunk, document, length in zip(chunks, documents, lengths, strict=True):
            score = 0.0
            for term in terms & document.keys():
                frequency = document[term]
                idf = math.log(1 + (len(chunks) - frequencies[term] + 0.5) / (frequencies[term] + 0.5))
                score += idf * frequency * 2.5 / (frequency + 1.5 * (0.25 + 0.75 * length / average))
            if score >= MIN_SCORE:
                scored.append((score, chunk))
        scored.sort(key=lambda pair: (-pair[0], pair[1].ordinal, pair[1].chunk_id))
        rankings.append([chunk for _, chunk in scored])
    return rankings


def _source_window(chunk: Chunk, terms: set[str], budget: int, *, prefer_late: bool) -> Chunk | None:
    """Choose a query-bearing verbatim window, used only if no whole result fits.

    Prefer complete source lines. A single line longer than the entire budget
    requires a character window; its coordinates still address the source text.
    Never spend a small leftover budget by blindly taking a chunk's prefix.
    """
    candidates: list[tuple[int, int]] = []
    line_spans: list[tuple[int, int]] = []
    offset = 0
    for line in chunk.text.splitlines(keepends=True):
        line_spans.append((offset, offset + len(line)))
        offset += len(line)
    for match in _WORDS.finditer(chunk.text):
        if not (set(_fusion_tokens(match.group())) & terms):
            continue
        line_index = next(index for index, (start, end) in enumerate(line_spans)
                          if start <= match.start() < end)
        start, end = line_spans[line_index]
        if end - start > budget:
            start = max(0, min(match.start() - budget // 3, len(chunk.text) - budget))
            end = min(len(chunk.text), start + budget)
        else:
            # Expand around an intact matching line while keeping intact neighbors.
            previous_index = line_index - 1
            while previous_index >= 0:
                previous = line_spans[previous_index][0]
                if end - previous > budget:
                    break
                start = previous
                previous_index -= 1
            following_index = line_index + 1
            while following_index < len(line_spans):
                following = line_spans[following_index][1]
                if following - start > budget:
                    break
                end = following
                following_index += 1
        # A character crop must not turn half of a CRLF pair into a new line.
        # Moving inward preserves the character budget and source coordinates.
        if 0 < start < len(chunk.text) and chunk.text[start - 1:start + 1] == "\r\n":
            start += 1
        if 0 < end < len(chunk.text) and chunk.text[end - 1:end + 1] == "\r\n":
            end -= 1
        candidates.append((start, end))
    if not candidates:
        return None
    start, end = max(candidates, key=lambda span: (
        len(set(_fusion_tokens(chunk.text[span[0]:span[1]])) & terms),
        span[0] if prefer_late else -span[0], span[1] - span[0],
    ))
    text = chunk.text[start:end]
    if not text.strip():
        return None
    line_start = chunk.line_start + len(_LINE_BREAK.findall(chunk.text[:start]))
    return chunk.model_copy(update={
        "chunk_id": _span_id(chunk.meeting_id, chunk.char_start + start, chunk.char_start + end),
        "text": text, "char_start": chunk.char_start + start, "char_end": chunk.char_start + end,
        "line_start": line_start, "line_end": line_start + len(text.splitlines()) - 1,
    })


def _span_id(meeting_id: str, start: int, end: int) -> str:
    return "c_" + hashlib.sha256(f"{meeting_id}:{start}:{end}".encode()).hexdigest()[:24]


def _coalesce_context(chunks: list[Chunk], max_window_chars: int) -> list[tuple[Chunk, list[Chunk]]]:
    """Pack selected contiguous source chunks into bounded, verifiable windows.

    Adjacency is checked by character offsets, never inferred from ordinal alone.
    Noncontiguous evidence is never concatenated into a purported source span.
    """
    windows: list[tuple[Chunk, list[Chunk]]] = []
    for chunk in sorted(chunks, key=lambda chunk: (chunk.char_start, chunk.chunk_id)):
        if windows:
            previous, sources = windows[-1]
            if (previous.meeting_id == chunk.meeting_id and previous.char_end == chunk.char_start
                    and len(previous.text) + len(chunk.text) <= max_window_chars):
                windows[-1] = (previous.model_copy(update={
                    "chunk_id": _span_id(chunk.meeting_id, previous.char_start, chunk.char_end),
                    "text": previous.text + chunk.text, "char_end": chunk.char_end,
                    "line_end": chunk.line_end,
                }), [*sources, chunk])
                continue
        windows.append((chunk, [chunk]))
    return windows


def retrieve_for_question(chunks: list[Chunk], question: str, planned_queries: list[str], *,
                          top_k: int = 6, max_chars: int = 6000) -> tuple[list[Chunk], dict]:
    """Fuse independent query routes, preserving question and temporal coverage.

    The original question has one full RRF vote; all distinct planned routes
    share one vote, so query verbosity/count cannot swamp it. Original-route
    seats are reserved before fusion filling. A final/change question additionally
    samples the latest two *relevant shortlisted* chunks and adjacent context;
    chronological position never establishes that an utterance is a decision.
    This remains a lexical heuristic, not semantic retrieval or entailment.

    ``top_k`` caps returned windows, which may coalesce consecutive source chunks;
    source_chunk_count exposes the difference from a top-k source-chunk baseline.
    Both use the strict ``max_chars`` budget. One window is capped at half the
    character budget (or two normal 900-character chunks, whichever is larger).

    ``retrieve`` intentionally remains the versioned baseline for old evaluations.
    Mixed-meeting input fails closed; callers must still apply tenant scoping.
    """
    if top_k < 0 or max_chars < 0:
        raise ValueError("retrieval budgets cannot be negative")
    if len({chunk.meeting_id for chunk in chunks}) > 1:
        raise ValueError("retrieve_for_question requires a single scoped meeting")
    sources = [{"source": "original", "query": question}]
    seen = {tuple(sorted(set(_fusion_tokens(question))))}
    for query in planned_queries:
        key = tuple(sorted(set(_fusion_tokens(query))))
        if key and key not in seen:
            sources.append({"source": "planned", "query": query})
            seen.add(key)
    temporal = bool(_TEMPORAL_QUESTION.search(question))
    diagnostics = {
        "strategy_version": FUSION_STRATEGY_VERSION, "query_sources": sources,
        "temporal_intent": temporal, "selected_ordinals": [], "context_chars": 0,
        "selected": [], "source_ordinals": [], "source_chunk_count": 0,
        "top_k": top_k, "max_chars": max_chars,
    }
    if not chunks or not top_k or not max_chars:
        return [], diagnostics
    ordered = sorted(chunks, key=lambda chunk: (chunk.ordinal, chunk.char_start, chunk.chunk_id))
    rankings = _independent_rankings(ordered, [source["query"] for source in sources])
    votes: Counter[str] = Counter()
    by_id = {chunk.chunk_id: chunk for chunk in ordered}
    for index, (source, ranking) in enumerate(zip(sources, rankings, strict=True)):
        weight = 1.0 if index == 0 else 1.0 / (len(sources) - 1)
        source["rrf_weight"] = weight
        source["ranked_ordinals"] = [chunk.ordinal for chunk in ranking]
        for rank, chunk in enumerate(ranking, start=1):
            votes[chunk.chunk_id] += weight / (60 + rank)
    fused = sorted((by_id[key] for key in votes), key=lambda chunk: (
        -votes[chunk.chunk_id], chunk.ordinal, chunk.chunk_id,
    ))
    priority: list[Chunk] = []
    reasons: dict[str, list[str]] = {}

    def enqueue(chunk: Chunk, reason: str) -> None:
        if chunk.chunk_id not in reasons:
            priority.append(chunk)
            reasons[chunk.chunk_id] = []
        if reason not in reasons[chunk.chunk_id]:
            reasons[chunk.chunk_id].append(reason)

    original = rankings[0]
    temporal_anchors = []
    if temporal and original:
        # Admit only strong original/fused matches, rather than any tail chatter.
        shortlist = {chunk.chunk_id: chunk for chunk in original[:max(3, top_k)]}
        original_ids = {chunk.chunk_id for chunk in original}
        shortlist.update({chunk.chunk_id: chunk for chunk in fused[:max(3, top_k)]
                          if chunk.chunk_id in original_ids})
        # A rewrite can recover an expressed commitment that the question phrases
        # indirectly. Admit its strongest matches, without giving a long rewrite
        # extra lexical votes or scanning the unfiltered transcript tail.
        for ranking in rankings[1:]:
            shortlist.update({chunk.chunk_id: chunk for chunk in ranking[:2]
                              if chunk.chunk_id in original_ids})
        temporal_anchors = sorted(shortlist.values(), key=lambda chunk: (
            -chunk.ordinal, -chunk.char_start, chunk.chunk_id,
        ))[:2]
        enqueue(temporal_anchors[0], "latest_relevant")
    neighbor_count = 0
    if temporal_anchors and top_k >= 2:
        anchor_index = ordered.index(temporal_anchors[0])
        # Preserve the question/answer or commitment/deadline surrounding a
        # closing utterance before lexical leaders spend the evidence budget.
        # At either boundary, take the second available neighbor on the same side.
        for distance in (-1, 1, -2, 2):
            adjacent = anchor_index + distance
            if not 0 <= adjacent < len(ordered):
                continue
            start, end = sorted((anchor_index, adjacent))
            if not all(ordered[index].char_end == ordered[index + 1].char_start
                       for index in range(start, end)):
                continue
            enqueue(ordered[adjacent], "adjacent_temporal_context")
            neighbor_count += 1
            if neighbor_count == 2:
                break
    # A temporal question often asks for both an earlier proposal and a current
    # decision. Preserve its strongest remaining matches before rewrite leaders;
    # otherwise adding closing context merely moves the evidence omission earlier.
    original_seats = max(2, top_k - neighbor_count) if temporal_anchors else 2
    for chunk in original[:original_seats]:
        enqueue(chunk, "original_query_reserve")
    # Give at most two distinct planned-route leaders coverage seats; duplicate
    # rewrites and weak routes cannot occupy every evidence slot.
    planned_seats = 0
    for ranking in rankings[1:]:
        if ranking and ranking[0].chunk_id not in reasons and planned_seats < 2:
            enqueue(ranking[0], "planned_query_coverage")
            planned_seats += 1
    if len(temporal_anchors) > 1:
        enqueue(temporal_anchors[1], "earlier_relevant_context")
    for chunk in fused:
        enqueue(chunk, "rrf")
    source_selected = []
    windows: list[tuple[Chunk, list[Chunk]]] = []
    remaining = max_chars
    max_window_chars = min(max_chars, max(1800, max_chars // 2))
    for chunk in priority:
        if chunk.text.strip() and len(chunk.text) <= min(remaining, max_window_chars):
            proposal = _coalesce_context([*source_selected, chunk], max_window_chars)
            if len(proposal) <= top_k:
                source_selected.append(chunk)
                windows = proposal
                remaining -= len(chunk.text)
    if not windows:
        terms = set(_fusion_tokens(question))
        for source in sources[1:]:
            terms.update(_fusion_tokens(source["query"]))
        for chunk in priority:
            window = _source_window(chunk, terms, max_window_chars, prefer_late=temporal)
            if window is not None:
                windows.append((window, [chunk]))
                reasons[chunk.chunk_id].append("source_window")
                break
    selected = [window for window, _ in windows]
    source_ordinals = [chunk.ordinal for _, sources in windows for chunk in sources]
    diagnostics.update({
        "selected_ordinals": [chunk.ordinal for chunk in selected],
        "context_chars": sum(len(chunk.text) for chunk in selected),
        "source_ordinals": source_ordinals, "source_chunk_count": len(source_ordinals),
        "max_window_chars": max_window_chars,
        "selected": [{"chunk_id": window.chunk_id, "ordinal": window.ordinal,
                      "char_start": window.char_start, "char_end": window.char_end,
                      "source_chunk_ids": [chunk.chunk_id for chunk in sources],
                      "source_ordinals": [chunk.ordinal for chunk in sources],
                      "reasons": sorted({reason for chunk in sources for reason in reasons[chunk.chunk_id]})}
                     for window, sources in windows],
    })
    return selected, diagnostics
