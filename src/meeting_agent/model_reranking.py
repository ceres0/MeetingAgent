"""Model reranking over an already-authorized source candidate pool."""

from __future__ import annotations

import time

from meeting_agent.chunk_context import enrich_child_context
from meeting_agent.cross_parent_context import build_model_contexts
from meeting_agent.evidence_packing import _validate
from meeting_agent.local_reranker import rank_by_scores


def rerank_source_pool(hierarchy, candidates, question, scorer, *, limit=20, input_mode="child"):
    by_id = _validate(hierarchy, candidates)
    if input_mode not in {"child", "context", "parent", "within_chain", "cross_chain"}:
        raise ValueError("unknown reranker source input mode")
    if len({row["chunk_id"] for row in candidates}) != len(candidates):
        raise ValueError("reranker candidates must have unique source IDs")
    input_by_id = by_id
    chain_contexts, chain_diagnostics = {}, None
    if input_mode in {"within_chain", "cross_chain"}:
        chain_contexts, chain_diagnostics = build_model_contexts(
            hierarchy, allow_cross_parent=input_mode == "cross_chain", max_context_chars=400,
        )
    if input_mode == "context":
        enriched, _ = enrich_child_context(hierarchy, max_context_chars=400)
        input_by_id = {child.chunk_id: child for child in enriched.children}
    parents = {parent.chunk_id: parent for parent in hierarchy.parents}
    texts, source_spans = [], []
    for row in candidates:
        child = by_id[row["chunk_id"]]
        if input_mode in {"within_chain", "cross_chain"}:
            context = chain_contexts[child.chunk_id]
            texts.append(context["text"])
            source_spans.append([(child.char_start, child.char_end)] + [
                (span["char_start"], span["char_end"]) for span in context["source_spans"]
            ])
        elif input_mode == "parent":
            parent = parents.get(child.parent_id)
            if (
                parent is None
                or not parent.char_start <= child.char_start < child.char_end <= parent.char_end
            ):
                raise ValueError("containing source parent required")
            texts.append(parent.text)
            source_spans.append([(parent.char_start, parent.char_end)])
        else:
            view = input_by_id[child.chunk_id]
            texts.append(view.search_text or view.text if input_mode == "context" else child.text)
            source_spans.append(
                [(child.char_start, child.char_end)]
                + [(s.char_start, s.char_end) for s in view.search_context_spans]
                if input_mode == "context"
                else [(child.char_start, child.char_end)]
            )
    started = time.perf_counter()
    results = scorer.score(question, texts) if candidates else []
    if len(results) != len(candidates):
        raise ValueError("reranker returned incorrect score count")
    scores = {
        row["chunk_id"]: result["score"] for row, result in zip(candidates, results, strict=True)
    }
    ranked = rank_by_scores(candidates, scores, limit=limit)
    return ranked, {
        "version": "source-child-model-rerank-v1",
        "fingerprint": scorer.fingerprint,
        "pool_count": len(candidates),
        "returned_candidates": len(ranked),
        "input_granularity": "original_child_text" if input_mode == "child" else input_mode,
        "input_source_spans": source_spans,
        **({
            "source_context_diagnostics": chain_diagnostics,
            "input_source_contexts": [
                {"chunk_id": row["chunk_id"], **{key: value for key, value in chain_contexts[row["chunk_id"]].items()
                                               if key != "text"}}
                for row in candidates
            ],
        } if chain_diagnostics is not None else {}),
        "input_truncation": False,
        "model_scores": [
            {"chunk_id": row["chunk_id"], **result}
            for row, result in zip(candidates, results, strict=True)
        ],
        "before": candidates,
        "after": ranked,
        "elapsed_ms": (time.perf_counter() - started) * 1000,
    }
