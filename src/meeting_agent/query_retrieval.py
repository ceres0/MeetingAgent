"""Question-only planning and inspectable rank fusion with coverage diversity.

No reference answers, evaluation labels or transcript are accepted by the
planner. The optional model uses the existing Plan contract; the offline path
only splits explicit question clauses. Reranking uses source text and retrieval
rank evidence, not a cross-encoder or a claim that an aspect has been answered.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Any

from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.retrieval import _ASR_INITIALISM, _fusion_tokens
from meeting_agent.schemas import Plan

PLANNING_VERSION = "question-clause-plan-v1"
RERANK_VERSION = "aspect-parent-rank-diversity-v1"
_INTERROGATIVE = re.compile(
    r"\b(?:what|why|how|who|whom|whose|where|when|which|whether)\b"
    r"|什么|为什么|为何|如何|怎么|谁|哪里|何时|什么时候|是否|哪些|多少|几[个项种]",
    re.IGNORECASE,
)
_CONJUNCTION = re.compile(
    r"\s+(?:and|also|as well as)\s+(?=(?:what|why|how|who|where|when|which|whether)\b)",
    re.IGNORECASE,
)


def _normalize(text: str) -> str:
    text = " ".join(unicodedata.normalize("NFKC", text).split())
    return _ASR_INITIALISM.sub(lambda match: match.group().replace("_", ""), text)


def _query_key(text: str) -> str:
    return _normalize(text).casefold().strip(" ?？。.;；!")


def _unique_texts(values: list[str]) -> list[str]:
    result, seen = [], set()
    for value in values:
        value = _normalize(value)
        key = _query_key(value)
        if key and key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _question_clauses(question: str) -> list[str]:
    hard = re.split(r"[;；?？\n]+", _CONJUNCTION.sub(";", question))
    clauses = []
    for item in hard:
        soft = [part.strip(" ,，") for part in re.split(r"[,，]+", item) if part.strip(" ,，")]
        # Do not turn noun lists such as "shipping, hardware, and labor costs"
        # into standalone queries. Every comma fragment must ask something.
        clauses.extend(soft if len(soft) > 1 and all(_INTERROGATIVE.search(part) for part in soft)
                       else [item.strip(" ,，")])
    return _unique_texts(clauses)


def _offline_plan(question: str) -> tuple[Plan, dict]:
    clauses = _question_clauses(question) or [_normalize(question)]
    # Keep every clause in a query where space permits, even with >3 aspects.
    groups = clauses[:2] + ["; ".join(clauses[2:])] if len(clauses) > 3 else clauses
    queries = _unique_texts([group[:300] for group in groups])
    aspects = _unique_texts([clause[:160] for clause in clauses[:6]])
    return Plan(queries=queries, aspects=aspects,
                rationale="Split explicit question clauses; preserve unresolved references and source terms."), {
        "clause_count": len(clauses),
        "query_truncation_count": sum(len(group) > 300 for group in groups),
        "aspect_truncation_count": sum(len(clause) > 160 for clause in clauses[:6]),
        "omitted_aspect_count": max(0, len(clauses) - 6),
    }


def plan_retrieval(question: str, *, planner: Any = None) -> tuple[Plan, dict]:
    """Return a Plan and explicit backend/fallback diagnostics.

    ``planner`` may expose the existing ``complete(stage, payload)`` method or
    be a callable receiving only the question. Its result is a Plan, a plan
    dict, or ``(plan, usage)``. Exceptions and invalid plans use the deterministic
    fallback, with only an error type retained (never exception text/secrets).
    ``None`` explicitly selects the deterministic backend; it is not a model failure.
    """
    if not isinstance(question, str) or not _query_key(question):
        raise ValueError("a nonempty question is required")
    diagnostics = {
        "planner_version": PLANNING_VERSION,
        "requested_backend": "model" if planner is not None else "deterministic",
        "actual_backend": "deterministic", "fallback": False,
        "fallback_reason": None, "question_only": True,
    }
    if planner is not None:
        try:
            response = (planner.complete("plan", {"question": question, "mode": "qa"})
                        if callable(getattr(planner, "complete", None)) else planner(question))
            raw, usage = response if isinstance(response, tuple) and len(response) == 2 else (response, {})
            proposed = raw if isinstance(raw, Plan) else Plan.model_validate(raw)
            queries = _unique_texts(proposed.queries)
            aspects = _unique_texts(proposed.aspects)
            result = Plan(queries=queries, aspects=aspects, rationale=proposed.rationale)
            # Existing providers return usage with these scalar fields. Raw
            # model replies, prompts, credentials and arbitrary extras stay out.
            safe_usage = {key: value for key, value in usage.items()
                          if key in {"provider", "model", "input_tokens", "output_tokens",
                                     "requests", "latency_ms", "prompt_version", "unknown_usage"}
                          and isinstance(value, (str, int, float, bool, type(None)))} if isinstance(usage, dict) else {}
            diagnostics.update(actual_backend="model", fallback=False, fallback_reason=None,
                               duplicate_query_count=len(proposed.queries) - len(queries), usage=safe_usage)
            return result, diagnostics
        except Exception as exc:
            diagnostics.update(fallback=True, fallback_reason="planner_failed_or_invalid", error_type=type(exc).__name__)
    result, detail = _offline_plan(question)
    return result, diagnostics | detail


def _validate_hierarchy(hierarchy: ChunkHierarchy) -> dict:
    children = {child.chunk_id: child for child in hierarchy.children}
    parents = {}
    for parent in hierarchy.parents:
        previous = parents.get(parent.chunk_id)
        if previous is not None and previous.model_dump(exclude={"ordinal"}) != parent.model_dump(exclude={"ordinal"}):
            raise ValueError("one parent ID must describe one authoritative source span")
        parents[parent.chunk_id] = parent
    if len(children) != len(hierarchy.children):
        raise ValueError("child IDs must be unique")
    if len({chunk.meeting_id for chunk in [*hierarchy.children, *hierarchy.parents]}) > 1:
        raise ValueError("one scoped meeting required")
    for chunk in [*hierarchy.children, *hierarchy.parents]:
        if (chunk.char_start < 0 or chunk.char_end <= chunk.char_start
                or chunk.char_end > len(hierarchy.transcript)
                or chunk.text != hierarchy.transcript[chunk.char_start:chunk.char_end]):
            raise ValueError("hierarchy chunks must match authoritative source spans")
    if any(child.parent_id is not None and child.parent_id not in parents for child in hierarchy.children):
        raise ValueError("child parent IDs must reference authoritative parents")
    return children


def _normalize_routes(question: str, query_routes: list[dict], children: dict) -> list[dict]:
    routes: dict[str, dict] = {}
    question_key = _query_key(question)
    for route in query_routes:
        query, source = route.get("query"), route.get("source")
        if not isinstance(query, str) or not _query_key(query) or source not in {"original", "aspect"}:
            raise ValueError("each query route needs a nonempty query and an explicit source")
        key = _query_key(query)
        if source == "original" and key != question_key:
            raise ValueError("the original route must preserve the question")
        # A planner repeating the original cannot obtain an additional vote.
        source = "original" if key == question_key else "aspect"
        current = routes.setdefault(key, {"query": _normalize(query), "source": source,
                                          "bm25": [], "dense": []})
        for backend in ("bm25", "dense"):
            rows = route.get(backend, [])
            if not isinstance(rows, list):
                raise ValueError("route rankings must be lists")
            seen = {row["chunk_id"] for row in current[backend]}
            for row in rows:
                if not isinstance(row, dict) or row.get("chunk_id") not in children:
                    raise ValueError("candidate IDs must reference authoritative children")
                child = children[row["chunk_id"]]
                if row.get("meeting_id", child.meeting_id) != child.meeting_id:
                    raise ValueError("candidate meeting scope does not match the hierarchy")
                if child.chunk_id not in seen:
                    # Deliberately drop incoming score/rank and arbitrary fields:
                    # the route's ordered unique IDs are its ranking authority.
                    current[backend].append({"chunk_id": child.chunk_id})
                    seen.add(child.chunk_id)
    normalized = sorted(routes.values(), key=lambda route: route["source"] != "original")
    if normalized and normalized[0]["source"] != "original":
        raise ValueError("an original-question route is required")
    planned_count = sum(route["source"] == "aspect" for route in normalized)
    for index, route in enumerate(normalized):
        route.update(query_index=index, weight=1.0 if route["source"] == "original" else 1.0 / planned_count)
    return normalized


def rerank_candidates(hierarchy: ChunkHierarchy, question: str, aspects: list[str],
                      query_routes: list[dict], *, limit: int = 20, pool_limit: int = 80,
                      strategy: str = "coverage") -> tuple[list[dict], dict]:
    """Fuse routes, retain a broad pool, then optionally diversify useful hits.

    The caller owns each backend's raw recall depth. Original-question routes
    receive one total RRF vote; unique planned queries share one further vote.
    Available BM25/dense modalities share their query's vote. ``rrf`` and
    ``coverage`` use the exact same pool for a controlled reranking comparison.

    Coverage scores are heuristic support from literal terms and aspect-query
    ranks. A soft parent novelty preference and diminishing aspect gains cannot
    promote a candidate below 60% of the best remaining fusion relevance. The
    first fused hit is preserved. No backend score scales are mixed.
    """
    if strategy not in {"rrf", "coverage"}:
        raise ValueError("strategy must be rrf or coverage")
    if type(limit) is not int or type(pool_limit) is not int or limit < 1 or pool_limit < limit:
        raise ValueError("candidate and pool limits must be positive; pool_limit must cover limit")
    if not isinstance(question, str) or not _query_key(question):
        raise ValueError("a nonempty question is required")
    if not isinstance(aspects, list) or any(not isinstance(aspect, str) for aspect in aspects):
        raise ValueError("aspects must be question-derived strings")
    aspects = _unique_texts(aspects)[:6]
    children = _validate_hierarchy(hierarchy)
    routes = _normalize_routes(question, query_routes, children)
    scores: Counter[str] = Counter()
    provenance: dict[str, list[dict]] = {}
    for route in routes:
        backends = [backend for backend in ("bm25", "dense") if route[backend]]
        for backend in backends:
            weight = route["weight"] / len(backends)
            for rank, row in enumerate(route[backend], 1):
                key = row["chunk_id"]
                scores[key] += weight / (60 + rank)
                provenance.setdefault(key, []).append({"query_index": route["query_index"],
                    "source": route["source"], "backend": backend, "rank": rank, "rrf_weight": weight})
    baseline = sorted(scores, key=lambda key: (-scores[key], children[key].char_start, key))[:pool_limit]
    documents = {key: set(_fusion_tokens(children[key].text)) for key in baseline}
    aspect_terms = [set(_fusion_tokens(aspect)) for aspect in aspects]
    frequencies = Counter(term for terms in aspect_terms for term in terms)
    # Shared entity terms are useful but cannot by themselves count as several
    # distinct requirements (e.g. the same product's price and launch date).
    distinct_terms = [{term for term in terms if frequencies[term] == 1} or terms for terms in aspect_terms]
    question_terms = set(_fusion_tokens(question))

    def overlap(terms: set, document: set) -> float:
        return len(terms & document) / len(terms) if terms else 0.0

    route_aspects = {route["query_index"]: [overlap(terms, set(_fusion_tokens(route["query"])))
                                           for terms in aspect_terms] for route in routes}
    supports, parent_ids = {}, {}
    for key in baseline:
        supports[key] = []
        for index, terms in enumerate(aspect_terms):
            literal = 0.75 * overlap(distinct_terms[index], documents[key]) + 0.25 * overlap(terms, documents[key])
            route_support = max((route_aspects[item["query_index"]][index] / (1 + item["rank"] / 6)
                                 for item in provenance[key] if item["source"] == "aspect"
                                 and item["rank"] <= 10 and route_aspects[item["query_index"]][index] >= 0.6), default=0.0)
            supports[key].append(max(literal, 0.65 * route_support))
        child = children[key]
        if hierarchy.config.parent_strategy == "flat":
            parent_ids[key] = [child.chunk_id]
        elif hierarchy.config.parent_strategy == "window":
            parent_ids[key] = [child.parent_id]
        else:
            parent_ids[key] = [parent.chunk_id for parent in hierarchy.parents
                               if parent.char_start < child.char_end and parent.char_end > child.char_start]
    maximum = max(scores.values(), default=1.0)
    selected, utilities = [], {}
    remaining = baseline.copy()
    best_support = [0.0] * len(aspects)
    parent_counts: Counter[str] = Counter()
    while remaining and len(selected) < limit:
        best_remaining = max(scores[key] for key in remaining)

        def utility(key: str, aspect_baseline: list[float] = best_support) -> float:
            relevance = scores[key] / maximum
            gain = [max(0.0, value - previous) for value, previous in zip(supports[key], aspect_baseline, strict=True)]
            aspect_gain = 0.25 * max(gain, default=0.0) + 0.08 * sum(gain) / max(1, len(gain))
            repeats = max((parent_counts[parent] for parent in parent_ids[key]), default=0)
            parent_gain = 0.16 / (1 + repeats)
            return relevance * (1 + 0.08 * overlap(question_terms, documents[key])) + aspect_gain + parent_gain

        if strategy == "rrf" or not selected:
            chosen = remaining[0]
        else:
            eligible = [key for key in remaining if scores[key] >= 0.6 * best_remaining]
            chosen = min(eligible, key=lambda key: (-utility(key), -scores[key], children[key].char_start, key))
        utilities[chosen] = utility(chosen) if strategy == "coverage" else scores[chosen]
        selected.append(chosen)
        remaining.remove(chosen)
        parent_counts.update(parent_ids[chosen])
        best_support = [max(previous, value) for previous, value in zip(best_support, supports[chosen], strict=True)]
    rows = [{"chunk_id": key, "rank": rank, "score": scores[key], "rerank_score": utilities[key],
             "parent_ids": parent_ids[key],
             "aspect_ids": [index for index, support in enumerate(supports[key]) if support >= 0.35],
             "source_aspects": [aspects[index] for index, support in enumerate(supports[key]) if support >= 0.35],
             "aspect_support": [round(value, 6) for value in supports[key]],
             "query_provenance": provenance[key]} for rank, key in enumerate(selected, 1)]
    diagnostics = {
        "rerank_version": RERANK_VERSION, "strategy": strategy,
        "support_method": "literal question terms and aspect-query ranks; unverified relevance",
        "raw_unique_candidate_count": len(scores), "pool_limit": pool_limit,
        "pool_candidate_ids": baseline, "candidate_limit": limit, "candidate_ids": selected,
        "aspects": aspects, "selected_parent_count": len(parent_counts),
        "query_routes": [{"query_index": route["query_index"], "query": route["query"],
                          "source": route["source"], "rrf_weight": route["weight"],
                          "bm25_count": len(route["bm25"]), "dense_count": len(route["dense"])} for route in routes],
        "candidates": rows,
    }
    assert all(math.isfinite(row["score"]) and math.isfinite(row["rerank_score"]) for row in rows)
    return rows, diagnostics
