"""Switchable local semantic retrieval; SQLite-provided chunks remain authoritative.

Controlled BM25/dense/hybrid comparisons share queries and the context packer.
The existing enhanced lexical workflow remains a separate compatibility mode.
"""

import time
from collections import Counter
from typing import Protocol

from meeting_agent.config import Settings
from meeting_agent.embeddings import EmbeddingError, OllamaEmbedder
from meeting_agent.retrieval import (
    _TEMPORAL_QUESTION,
    _coalesce_context,
    _fusion_tokens,
    _independent_rankings,
    _source_window,
    retrieve_for_question,
)
from meeting_agent.schemas import Chunk
from meeting_agent.vector_index import QdrantIndex, VectorIndexError

HYBRID_VERSION = "scoped-dense-bm25-rrf-v1"


class RetrieverPort(Protocol):
    def retrieve(self, workspace_id: str, meeting_id: str, chunks: list[Chunk], question: str,
                 planned_queries: list[str], *, top_k: int = 6, max_chars: int = 6000) -> tuple[list[Chunk], dict]: ...


def lexical_ranking(chunks: list[Chunk], query: str, limit: int = 20) -> list[dict]:
    """Use the current lexical tokenizer/IDF scope; no Qdrant BM25 substitution."""
    ranked = _independent_rankings(chunks, [query])[0] if chunks else []
    return [{"chunk_id": c.chunk_id, "rank": i, "score": None}
            for i, c in enumerate(ranked[:limit], start=1)]


def rrf(rankings: list[list[dict]], *, weights: list[float] | None = None,
        limit: int = 20, constant: int = 60) -> list[dict]:
    if constant < 1 or limit < 1:
        raise ValueError("fusion bounds must be positive")
    weights = weights or [1.0] * len(rankings)
    if len(weights) != len(rankings) or any(w <= 0 for w in weights):
        raise ValueError("one positive fusion weight per route is required")
    scores: Counter[str] = Counter()
    for rows, weight in zip(rankings, weights, strict=True):
        seen = set()
        for rank, row in enumerate(rows, start=1):
            key = row["chunk_id"]
            if key not in seen:
                scores[key] += weight / (constant + rank)
                seen.add(key)
    ordered = sorted(scores, key=lambda key: (-scores[key], key))[:limit]
    return [{"chunk_id": key, "rank": i, "score": scores[key]}
            for i, key in enumerate(ordered, start=1)]


def pack_context(chunks: list[Chunk], candidates: list[dict], question: str, *, top_k=6,
                 max_chars=6000, temporal=True) -> tuple[list[Chunk], dict]:
    """One packer for every controlled retrieval arm, using only source spans."""
    if top_k < 1 or max_chars < 1:
        raise ValueError("context limits must be positive")
    if len({c.meeting_id for c in chunks}) > 1:
        raise ValueError("one scoped meeting required")
    by_id = {c.chunk_id: c for c in chunks}
    if len(by_id) != len(chunks) or any(row["chunk_id"] not in by_id for row in candidates):
        raise ValueError("candidate IDs must refer to unique authoritative chunks")
    ordered = sorted(chunks, key=lambda c: (c.char_start, c.ordinal))
    priority: list[Chunk] = []
    reasons: dict[str, list[str]] = {}

    def add(chunk, reason):
        if chunk.chunk_id not in reasons:
            priority.append(chunk)
            reasons[chunk.chunk_id] = []
        reasons[chunk.chunk_id].append(reason)

    temporal_intent = temporal and bool(_TEMPORAL_QUESTION.search(question))
    if temporal_intent and candidates:
        anchor = max((by_id[row["chunk_id"]] for row in candidates[:top_k]), key=lambda c: c.char_start)
        add(anchor, "latest_relevant")
        pos = ordered.index(anchor)
        neighbors = [i for i in (pos - 1, pos + 1) if 0 <= i < len(ordered)]
        if len(neighbors) < 2:
            neighbors += [i for i in (pos - 2, pos + 2) if 0 <= i < len(ordered)][:2-len(neighbors)]
        for i in sorted(neighbors):
            neighbor = ordered[i]
            lo, hi = sorted((i, pos))
            if all(ordered[j].char_end == ordered[j + 1].char_start for j in range(lo, hi)):
                add(neighbor, "temporal_neighbor")
    for row in candidates:
        add(by_id[row["chunk_id"]], "candidate_rank")
    selected: list[Chunk] = []
    windows = []
    remaining = max_chars
    window_cap = min(max_chars, max(1800, max_chars // 2))
    for chunk in priority:
        if len(chunk.text) > remaining or not chunk.text.strip():
            continue
        proposal = _coalesce_context([*selected, chunk], window_cap)
        if len(proposal) <= top_k:
            selected.append(chunk)
            windows = proposal
            remaining -= len(chunk.text)
    if not windows:
        for chunk in priority:
            window = _source_window(chunk, set(_fusion_tokens(question)), window_cap, prefer_late=temporal_intent)
            if window is not None:
                windows = [(window, [chunk])]
                break
    evidence = [window for window, _ in windows]
    diagnostics = {"packer_version": "shared-whole-context-v1", "temporal_intent": temporal_intent,
                   "context_chars": sum(len(c.text) for c in evidence),
                   "source_ordinals": [c.ordinal for _, sources in windows for c in sources],
                   "selected": [{"chunk_id": window.chunk_id, "char_start": window.char_start,
                                 "char_end": window.char_end, "source_chunk_ids": [c.chunk_id for c in sources]}
                                for window, sources in windows]}
    return evidence, diagnostics


class RetrievalService:
    def __init__(self, settings: Settings, *, index=None, embedder=None):
        self.settings = settings
        self._index = index
        self._embedder = embedder
        self._owns_index = index is None
        self._owns_embedder = embedder is None

    @property
    def embedder(self):
        if self._embedder is None:
            self._embedder = OllamaEmbedder(
                self.settings.ollama_url, self.settings.embedding_model,
                dimension=self.settings.embedding_dimension, timeout=self.settings.embedding_timeout,
                batch_size=self.settings.embedding_batch_size,
                cache_path=self.settings.data_dir / "embedding-cache.db",
                num_gpu=self.settings.embedding_num_gpu,
            )
        return self._embedder

    @property
    def index(self):
        if self._index is None:
            self._index = QdrantIndex(self.settings.qdrant_url, self.settings.qdrant_collection,
                self.embedder, self.settings.data_dir / "vector-index.db",
                dimension=self.settings.embedding_dimension,
                api_key=self.settings.qdrant_api_key.get_secret_value() or None)
        return self._index

    def index_meeting(self, workspace_id: str, meeting_id: str, chunks: list[Chunk], *, force=False) -> dict:
        return self.index.build(workspace_id, meeting_id, chunks, force=force)

    def controlled(self, workspace_id: str, meeting_id: str, chunks: list[Chunk], question: str,
                   planned_queries: list[str], *, mode: str, top_k=6, max_chars=6000,
                   temporal=True) -> tuple[list[Chunk], dict]:
        """Never fall back in controlled evaluations: a service failure is a failure."""
        if mode not in {"bm25", "dense", "hybrid"}:
            raise ValueError("unsupported retrieval mode")
        if any(c.meeting_id != meeting_id for c in chunks):
            raise ValueError("chunks do not match requested meeting")
        queries = list(dict.fromkeys([question, *planned_queries]))
        weights = [1.0] + ([1.0 / (len(queries)-1)] * (len(queries)-1) if len(queries) > 1 else [])
        limit = self.settings.retrieval_candidates
        started = time.monotonic()
        lexical, dense = [], []
        route_details = []
        for query, weight in zip(queries, weights, strict=True):
            left = lexical_ranking(chunks, query, limit) if mode in {"bm25", "hybrid"} else []
            right = self.index.search(workspace_id, meeting_id, chunks, query, limit=limit,
                                      exact=self.settings.vector_exact) if mode in {"dense", "hybrid"} else []
            lexical.append(left)
            dense.append(right)
            route_details.append({"query": query, "weight": weight, "bm25_ids": [h["chunk_id"] for h in left],
                                  "dense_ids": [h["chunk_id"] for h in right]})
        bm25_rank = rrf(lexical, weights=weights, limit=limit)
        dense_rank = rrf(dense, weights=weights, limit=limit)
        candidates = bm25_rank if mode == "bm25" else dense_rank if mode == "dense" else rrf([bm25_rank, dense_rank], limit=limit)
        evidence, packing = pack_context(chunks, candidates, question, top_k=top_k,
                                         max_chars=max_chars, temporal=temporal)
        return evidence, {"strategy_version": HYBRID_VERSION, "requested_mode": mode,
                          "actual_mode": mode, "fallback": False, "profile": "controlled_common_packer",
                          "exact": self.settings.vector_exact, "candidate_limit": limit,
                          "rrf_constant": 60, "query_routes": route_details,
                          "candidate_ids": [h["chunk_id"] for h in candidates],
                          "candidate_ranks": candidates,
                          "retrieval_ms": round((time.monotonic()-started)*1000, 3), **packing}

    def retrieve(self, workspace_id: str, meeting_id: str, chunks: list[Chunk], question: str,
                 planned_queries: list[str], *, top_k=6, max_chars=6000) -> tuple[list[Chunk], dict]:
        mode = self.settings.retrieval_mode
        if mode == "bm25":
            evidence, trace = retrieve_for_question(chunks, question, planned_queries,
                                                     top_k=top_k, max_chars=max_chars)
            return evidence, trace | {"requested_mode": mode, "actual_mode": "bm25",
                                      "fallback": False, "profile": "existing_enhanced_bm25"}
        try:
            return self.controlled(workspace_id, meeting_id, chunks, question, planned_queries,
                                    mode=mode, top_k=top_k, max_chars=max_chars)
        except (EmbeddingError, VectorIndexError) as exc:
            if not self.settings.retrieval_fallback:
                raise
            evidence, trace = retrieve_for_question(chunks, question, planned_queries,
                                                     top_k=top_k, max_chars=max_chars)
            return evidence, trace | {"requested_mode": mode, "actual_mode": "bm25",
                                      "fallback": True, "fallback_reason": type(exc).__name__,
                                      "profile": "existing_enhanced_bm25"}

    def close(self):
        if self._index is not None and self._owns_index:
            self._index.close()
        if self._embedder is not None and self._owns_embedder:
            self._embedder.close()
