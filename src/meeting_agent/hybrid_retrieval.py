"""Switchable local semantic retrieval; SQLite-provided chunks remain authoritative.

Controlled BM25/dense/hybrid comparisons share queries and the context packer.
The existing enhanced lexical workflow remains a separate compatibility mode.
"""

import hashlib
import json
import time
from collections import Counter, OrderedDict
from dataclasses import replace
from typing import Protocol

from meeting_agent.budget_parent_chunking import budgetize_hierarchy
from meeting_agent.chunk_context import enrich_child_context
from meeting_agent.chunk_profiles import resolve_chunking_config
from meeting_agent.chunk_transforms import apply_dependency_overlap, semantic_hierarchy_from_chunks
from meeting_agent.chunking import ChunkHierarchy, ChunkingConfig, hierarchy_from_chunks
from meeting_agent.config import Settings
from meeting_agent.embeddings import EmbeddingError, OllamaEmbedder
from meeting_agent.evidence_packing import pack_evidence_context
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.query_retrieval import plan_retrieval, rerank_candidates
from meeting_agent.retrieval import (
    _TEMPORAL_QUESTION,
    _coalesce_context,
    _fusion_tokens,
    _independent_rankings,
    _source_window,
    retrieve_for_question,
)
from meeting_agent.schemas import Chunk, RetrievalFilters
from meeting_agent.semantic_chunking import SemanticChunkingConfig
from meeting_agent.vector_index import QdrantIndex, VectorIndexError

HYBRID_VERSION = "scoped-dense-bm25-rrf-v1"


class RetrieverPort(Protocol):
    def retrieve(self, workspace_id: str, meeting_id: str, chunks: list[Chunk], question: str,
                 planned_queries: list[str], *, top_k: int = 6, max_chars: int = 6000,
                 filters: RetrievalFilters | None = None,
                 aspects: list[str] | None = None) -> tuple[list[Chunk], dict]: ...


def lexical_ranking(chunks: list[Chunk], query: str, limit: int = 20) -> list[dict]:
    """Use the current lexical tokenizer/IDF scope; no Qdrant BM25 substitution."""
    # Index-only context never replaces the authoritative source returned below.
    searchable = [chunk.model_copy(update={"text": chunk.search_text}) if chunk.search_text else chunk
                  for chunk in chunks]
    ranked = _independent_rankings(searchable, [query])[0] if chunks else []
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
    def __init__(self, settings: Settings, *, index=None, embedder=None, reranker=None):
        self.settings = settings
        self._index = index
        self._embedder = embedder
        self._owns_index = index is None
        self._owns_embedder = embedder is None
        self._reranker = reranker
        self._owns_reranker = reranker is None
        self._hierarchies: OrderedDict[str, ChunkHierarchy] = OrderedDict()

    def chunking_config(self) -> ChunkingConfig | SemanticChunkingConfig:
        return resolve_chunking_config(self.settings)

    @property
    def reranker(self):
        if self._reranker is None:
            from meeting_agent.local_reranker import LocalCrossEncoder

            self._reranker = LocalCrossEncoder(self.settings.reranker_model_dir,
                self.settings.reranker_manifest, self.settings.data_dir / "reranker-scores.sqlite")
        return self._reranker

    def prepare_hierarchy(self, workspace_id: str, meeting_id: str, chunks: list[Chunk], *,
                          config: ChunkingConfig | SemanticChunkingConfig | None = None) -> ChunkHierarchy:
        if not workspace_id or any(chunk.meeting_id != meeting_id for chunk in chunks):
            raise ValueError("chunks do not match requested scope")
        config = config or self.chunking_config()
        embedder = self.embedder if config.semantic_backend == "embedding" else None
        fingerprint = embedder.fingerprint() if embedder is not None else "lexical"
        if embedder is not None and self.settings.chunking_profile is not None:
            profile = json.loads(self.settings.chunking_profile.read_text(encoding="utf-8"))
            expected = profile.get("embedding_identity", {}).get("fingerprint")
            if expected is not None and expected != fingerprint:
                raise EmbeddingError("CHUNKING_PROFILE_MODEL_CHANGED")
        key = hashlib.sha256(json.dumps([
            workspace_id, meeting_id, repr(config), fingerprint,
            self.settings.child_search_context, self.settings.parent_dependency_overlap,
            self.settings.dependency_context_chars,
            self.settings.source_topic_refinement,
            self.settings.budget_parent_passages, self.settings.max_context_chars,
            [chunk.model_dump(mode="json") for chunk in chunks],
        ], sort_keys=True).encode()).hexdigest()
        if key not in self._hierarchies:
            builder = semantic_hierarchy_from_chunks if isinstance(config, SemanticChunkingConfig) else hierarchy_from_chunks
            options = {"refine_source_topics": self.settings.source_topic_refinement} if isinstance(config, SemanticChunkingConfig) else {}
            hierarchy = builder(chunks, config=config, embedder=embedder, **options)
            if self.settings.budget_parent_passages:
                hierarchy, _, _ = budgetize_hierarchy(hierarchy, config=config, embedder=embedder,
                                                       context_budget=self.settings.max_context_chars, top_k=6)
            if self.settings.child_search_context:
                hierarchy, _ = enrich_child_context(hierarchy, max_context_chars=self.settings.dependency_context_chars)
            if self.settings.parent_dependency_overlap:
                hierarchy, _ = apply_dependency_overlap(hierarchy, max_context_chars=self.settings.dependency_context_chars)
            self._hierarchies[key] = hierarchy
            while len(self._hierarchies) > 8:
                self._hierarchies.popitem(last=False)
        self._hierarchies.move_to_end(key)
        return self._hierarchies[key]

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
        if self.settings.retrieval_structure == "parent_child":
            hierarchy = self.prepare_hierarchy(workspace_id, meeting_id, chunks)
            return self.index.build(workspace_id, meeting_id, hierarchy.children, force=force) | {
                "chunking": hierarchy.diagnostics,
            }
        return self.index.build(workspace_id, meeting_id, chunks, force=force)

    def _pack(self, hierarchy: ChunkHierarchy, candidates: list[dict], question: str, *,
              top_k: int, max_chars: int, aspects: list[str] | None = None,
              filters: RetrievalFilters | None = None) -> tuple[list[Chunk], dict]:
        if self.settings.linked_parent_selection:
            from meeting_agent.linked_parent_selection import pack_linked_parent_context

            return pack_linked_parent_context(hierarchy, candidates, question, top_k=top_k, max_chars=max_chars)
        if self.settings.aspect_coverage_selection:
            from meeting_agent.aspect_recall import aspect_queries, coverage_select

            by_id = {child.chunk_id: child for child in hierarchy.children}
            values = []
            for query in aspect_queries(question):
                scores = self.reranker.score(query, [by_id[row["chunk_id"]].text for row in candidates])
                values.append({row["chunk_id"]: scored["score"] for row, scored in zip(candidates, scores, strict=True)})
            return coverage_select(hierarchy, candidates, question, values, top_k=top_k, max_chars=max_chars)
        if self.settings.context_packing in {"budget_whole", "budget_crop"}:
            from meeting_agent.budget_selection import pack_budget_selection

            return pack_budget_selection(hierarchy, candidates, question,
                                         policy=self.settings.context_packing, top_k=top_k, max_chars=max_chars)
        if self.settings.dependency_protect_cut:
            from meeting_agent.dependency_returns import protect_return_boundaries

            view, boundary_trace = protect_return_boundaries(hierarchy, enabled=True)
            chunks, trace = pack_parent_context(view, candidates, question, top_k=top_k, max_chars=max_chars)
            return chunks, trace | {"B1": boundary_trace}
        if self.settings.dependency_return_expansion:
            from meeting_agent.dependency_returns import expand_dependency_returns

            return expand_dependency_returns(hierarchy, candidates, question, enabled=True,
                                             top_k=top_k, max_chars=max_chars,
                                             allowed_source_spans=[(c.char_start, c.char_end)
                                                 for c in filter_chunks(hierarchy.children, filters)]
                                             if filters is not None else None)
        if self.settings.context_packing == "parent" or hierarchy.config.parent_strategy == "flat":
            return pack_parent_context(hierarchy, candidates, question, top_k=top_k, max_chars=max_chars)
        return pack_evidence_context(hierarchy, candidates, question, top_k=top_k, max_chars=max_chars,
                                     aspects=aspects if self.settings.context_use_planned_aspects else None,
                                     temporal=self.settings.context_temporal,
                                     policy=self.settings.context_packing)

    def retrieve_aspects(self, workspace_id: str, meeting_id: str, hierarchy: ChunkHierarchy,
                         question: str, planned_queries: list[str], *, mode: str,
                         aspects: list[str] | None = None, filters: RetrievalFilters | None = None,
                         top_k: int = 6, max_chars: int = 6000) -> tuple[list[Chunk], dict]:
        """Wider per-query recall and source-aware reranking; no internal model call."""
        if mode not in {"bm25", "dense", "hybrid"} or not workspace_id:
            raise ValueError("valid retrieval mode and workspace required")
        if any(chunk.meeting_id != meeting_id for chunk in hierarchy.children):
            raise ValueError("chunks do not match requested scope")
        filters = RetrievalFilters.model_validate(filters) if filters is not None else None
        planning = {"actual_backend": "provided", "question_only": True}
        if not planned_queries:
            plan, planning = plan_retrieval(question)
            planned_queries = plan.queries
            aspects = aspects or plan.aspects
        queries = list(dict.fromkeys([question, *planned_queries]))
        children = hierarchy.children
        eligible = filter_chunks(children, filters)
        eligible_ids = {child.chunk_id for child in eligible}
        routes = []
        started = time.monotonic()
        for index, query in enumerate(queries):
            left = lexical_ranking(eligible, query, self.settings.retrieval_route_candidates) if mode in {"bm25", "hybrid"} else []
            right = []
            if eligible and mode in {"dense", "hybrid"}:
                kwargs = {"filters": filters} if filters is not None else {}
                right = self.index.search(workspace_id, meeting_id, children, query,
                    limit=self.settings.retrieval_route_candidates, exact=self.settings.vector_exact, **kwargs)
                if any(row["chunk_id"] not in eligible_ids for row in right):
                    raise VectorIndexError("Vector candidates violate structured filters.")
            routes.append({"query": query, "source": "original" if index == 0 else "aspect",
                           "bm25": left, "dense": right})
        candidates, ranking = rerank_candidates(hierarchy, question, aspects or [], routes,
            limit=self.settings.retrieval_candidates, pool_limit=self.settings.retrieval_pool_candidates,
            strategy=self.settings.retrieval_reranking)
        structured_only = bool(not candidates and eligible and filters is not None
                               and filters.model_dump(exclude_none=True) and mode in {"bm25", "hybrid"})
        if structured_only:
            ordered = sorted(eligible, key=lambda child: (child.char_start, child.ordinal, child.chunk_id))
            candidates = [{"chunk_id": child.chunk_id, "rank": rank, "score": None}
                          for rank, child in enumerate(ordered[:self.settings.retrieval_candidates], 1)]
        evidence, packing = self._pack(hierarchy, candidates, question, top_k=top_k,
                                      max_chars=max_chars, aspects=aspects, filters=filters)
        return evidence, {
            **ranking, **packing, "strategy_version": "aspect-parent-retrieval-v1",
            "profile": "aspect_parent_child", "requested_mode": mode, "actual_mode": mode,
            "fallback": False, "exact": self.settings.vector_exact,
            "candidate_limit": self.settings.retrieval_candidates,
            "route_candidate_limit": self.settings.retrieval_route_candidates,
            "pool_candidate_limit": self.settings.retrieval_pool_candidates,
            "candidate_ids": [row["chunk_id"] for row in candidates], "candidate_ranks": candidates,
            "planning": planning, "aspect_count": len(aspects or []), "chunking": hierarchy.diagnostics,
            "retrieval_aspects": ranking.get("aspects", []), "packing_aspects": packing.get("aspects", []),
            "filters": filters.model_dump(exclude_none=True) if filters is not None else None,
            "eligible_child_count": len(eligible), "metadata_only_fallback": structured_only,
            "candidate_route": "structured_only" if structured_only else self.settings.retrieval_reranking,
            "filter_scope": "matching_children; returned_parents_include_discussion_context",
            "retrieval_ms": round((time.monotonic() - started) * 1000, 3),
        }

    def retrieve_hierarchy(self, workspace_id: str, meeting_id: str, hierarchy: ChunkHierarchy,
                           question: str, planned_queries: list[str], *, mode: str,
                           top_k: int = 6, max_chars: int = 6000,
                           filters: RetrievalFilters | None = None,
                           aspects: list[str] | None = None) -> tuple[list[Chunk], dict]:
        """Rank children once, then expand their source parents. Never silently fall back."""
        if mode not in {"bm25", "dense", "hybrid"}:
            raise ValueError("unsupported retrieval mode")
        if not workspace_id or any(chunk.meeting_id != meeting_id for chunk in hierarchy.children):
            raise ValueError("chunks do not match requested scope")
        if filters is not None:
            filters = RetrievalFilters.model_validate(filters)
        started = time.monotonic()
        chunks = hierarchy.children
        eligible = filter_chunks(chunks, filters)
        if self.settings.query_aspect_recall:
            if planned_queries:
                raise ValueError("question-only aspect recall cannot consume supplied planner queries")
            from meeting_agent.aspect_recall import aspect_queries

            planned_queries = aspect_queries(question)
        queries = list(dict.fromkeys([question, *planned_queries]))
        weights = [1.0] + ([1.0 / (len(queries) - 1)] * (len(queries) - 1) if len(queries) > 1 else [])
        limit = self.settings.retrieval_candidates
        route_limit = self.settings.standard_route_candidates or limit
        lexical, dense, routes = [], [], []
        for query, weight in zip(queries, weights, strict=True):
            left = lexical_ranking(eligible, query, route_limit) if mode in {"bm25", "hybrid"} else []
            right = []
            if eligible and mode in {"dense", "hybrid"}:
                kwargs = {"filters": filters} if filters is not None else {}
                right = self.index.search(workspace_id, meeting_id, chunks, query,
                                          limit=route_limit, exact=self.settings.vector_exact, **kwargs)
                eligible_ids = {chunk.chunk_id for chunk in eligible}
                if any(row["chunk_id"] not in eligible_ids for row in right):
                    raise VectorIndexError("Vector candidates violate structured filters.")
            lexical.append(left)
            dense.append(right)
            routes.append({"query": query, "weight": weight,
                           "bm25_ids": [row["chunk_id"] for row in left],
                           "dense_ids": [row["chunk_id"] for row in right]})
        bm25_rank = rrf(lexical, weights=weights, limit=route_limit)
        dense_rank = rrf(dense, weights=weights, limit=route_limit)
        candidates = (bm25_rank[:limit] if mode == "bm25" else dense_rank[:limit] if mode == "dense"
                      else rrf([bm25_rank, dense_rank], limit=limit))
        model_reranking = None
        if self.settings.model_reranker != "none":
            if mode != "hybrid" or (len(queries) != 1 and not self.settings.query_aspect_recall):
                raise ValueError("model reranker experiment requires original-question Hybrid retrieval")
            from meeting_agent.model_reranking import rerank_source_pool

            pool = candidates if self.settings.model_reranker == "fused20" else rrf([bm25_rank, dense_rank], limit=2 * limit)
            candidates, model_reranking = rerank_source_pool(hierarchy, pool, question, self.reranker,
                                                           limit=limit, input_mode=self.settings.reranker_input)
            model_reranking["placement"] = self.settings.model_reranker
        structured_only = bool(not candidates and eligible and filters is not None
                               and filters.model_dump(exclude_none=True)
                               and mode in {"bm25", "hybrid"})
        if structured_only:
            # An exact source constraint is useful even when its name exists only
            # in metadata ("What did Alice say?"). This route has no semantic
            # relevance score, and is never enabled by an empty/missing filter.
            ordered = sorted(eligible, key=lambda chunk: (chunk.char_start, chunk.ordinal, chunk.chunk_id))
            candidates = [{"chunk_id": chunk.chunk_id, "rank": rank, "score": None}
                          for rank, chunk in enumerate(ordered[:limit], start=1)]
        evidence, packing = self._pack(hierarchy, candidates, question,
                                      top_k=top_k, max_chars=max_chars, aspects=aspects, filters=filters)
        return evidence, {
            "strategy_version": "parent-child-rrf-v1", "profile": "controlled_parent_child",
            **({"route_candidate_limit": route_limit} if self.settings.standard_route_candidates is not None else {}),
            **({"model_reranking": model_reranking} if model_reranking is not None else {}),
            "requested_mode": mode, "actual_mode": mode, "fallback": False,
            "exact": self.settings.vector_exact, "candidate_limit": limit, "rrf_constant": 60,
            "candidate_ids": [row["chunk_id"] for row in candidates], "candidate_ranks": candidates,
            "query_routes": routes, "chunking": hierarchy.diagnostics,
            "filters": filters.model_dump(exclude_none=True) if filters is not None else None,
            "eligible_child_count": len(eligible),
            "candidate_route": "structured_only" if structured_only else mode,
            "metadata_only_fallback": structured_only,
            "filter_scope": "matching_children; returned_parents_include_discussion_context",
            "retrieval_ms": round((time.monotonic() - started) * 1000, 3), **packing,
        }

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
                 planned_queries: list[str], *, top_k=6, max_chars=6000,
                 filters: RetrievalFilters | None = None,
                 aspects: list[str] | None = None) -> tuple[list[Chunk], dict]:
        mode = self.settings.retrieval_mode
        # Explicit metadata constraints always take the source-aware path. Legacy
        # coalescing/temporal neighbors would otherwise bypass those constraints.
        if self.settings.retrieval_structure == "parent_child" or filters is not None:
            hierarchy = None
            try:
                hierarchy = self.prepare_hierarchy(workspace_id, meeting_id, chunks)
                method = self.retrieve_aspects if self.settings.retrieval_pipeline == "aspect" else self.retrieve_hierarchy
                return method(workspace_id, meeting_id, hierarchy, question,
                                               planned_queries, mode=mode, top_k=top_k,
                                               max_chars=max_chars, filters=filters, aspects=aspects)
            except (EmbeddingError, VectorIndexError) as exc:
                if not self.settings.retrieval_fallback:
                    raise
                segmentation_fallback = hierarchy is None
                if hierarchy is None:
                    hierarchy = self.prepare_hierarchy(workspace_id, meeting_id, chunks,
                        config=replace(self.chunking_config(), semantic_backend="lexical"))
                method = self.retrieve_aspects if self.settings.retrieval_pipeline == "aspect" else self.retrieve_hierarchy
                evidence, trace = method(workspace_id, meeting_id, hierarchy,
                    question, planned_queries, mode="bm25", top_k=top_k,
                    max_chars=max_chars, filters=filters, aspects=aspects)
                return evidence, trace | {
                    "requested_mode": mode, "fallback": True,
                    "fallback_reason": type(exc).__name__, "segmentation_fallback": segmentation_fallback,
                    "requested_chunking_backend": self.chunking_config().semantic_backend,
                }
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
        self._hierarchies.clear()
        if self._index is not None and self._owns_index:
            self._index.close()
        if self._embedder is not None and self._owns_embedder:
            self._embedder.close()
        if self._reranker is not None and self._owns_reranker:
            self._reranker.close()
