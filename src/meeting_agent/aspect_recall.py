"""Question-only aspect recall and isolated aspect-aware return selection.

No source facts, gold spans, answer terms or case IDs are accepted by the query
builder. Selection scores are model relevance heuristics, not proof of support.
"""

from __future__ import annotations

import re

from meeting_agent.local_reranker import rank_by_scores
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.query_retrieval import _question_clauses

VERSION = "question-aspect-recall-v1"
_REFERENCE = re.compile(
    r"\b(?:it|its|they|their|them|this|that|those|these)\b|他们|它|其|这样|这些|该|这个", re.I
)


def aspect_queries(question):
    if not isinstance(question, str) or not question.strip():
        raise ValueError("nonempty question required")
    clauses = _question_clauses(question)
    if len(clauses) < 2:
        return []
    if len(clauses) > 3:
        clauses = clauses[:2] + ["; ".join(clauses[2:])]
    result = []
    for index, clause in enumerate(clauses):
        query = clause
        if index and _REFERENCE.search(clause):
            query += "\nQuestion context: " + clauses[0]
        if query not in result and query != question:
            result.append(query)
    return result


def coverage_select(hierarchy, candidates, question, aspect_scores, *, top_k=6, max_chars=6000):
    """Reserve at most one whole parent per explicit aspect, then original R1 order.

    Gate: chosen support child must be within original R1 pool AND aspect top5.
    If no support passes, keep that aspect unresolved. No clipping or extra pool
    is invented: use the original parent packer with a traceable anchor order.
    """
    children = {c.chunk_id: c for c in hierarchy.children}
    if any(r["chunk_id"] not in children for r in candidates):
        raise ValueError("outside candidate scope")
    if not aspect_scores:
        return pack_parent_context(
            hierarchy, candidates, question, top_k=top_k, max_chars=max_chars
        )
    ids = {r["chunk_id"] for r in candidates}
    original = {r["chunk_id"]: i + 1 for i, r in enumerate(candidates)}
    parents = {p.chunk_id: p for p in hierarchy.parents}
    for cid in ids:
        c = children[cid]
        p = parents.get(c.parent_id)
        if (
            p is None
            or p.meeting_id != c.meeting_id
            or not p.char_start <= c.char_start < c.char_end <= p.char_end
        ):
            raise ValueError("authoritative containing parent required")
    chosen = []
    seen = set()
    reserved = []
    decisions = []
    cost = 0
    for index, scores in enumerate(aspect_scores):
        ranked = rank_by_scores(candidates, scores, limit=len(candidates) or 1)
        eligible = [r for r in ranked[:5] if r["chunk_id"] in original]
        support = (
            eligible[0]
            if eligible and children[eligible[0]["chunk_id"]].parent_id in seen
            else None
        )
        if support:
            decisions.append(
                {
                    "aspect": index,
                    "status": "already_represented_by_selected_parent",
                    "support_chunk": support["chunk_id"],
                }
            )
            continue
        for row in eligible:
            p = parents[children[row["chunk_id"]].parent_id]
            if p.chunk_id not in seen and cost + len(p.text) <= max_chars and len(reserved) < top_k:
                chosen.append(row)
                seen.add(p.chunk_id)
                reserved.append(p.chunk_id)
                cost += len(p.text)
                decisions.append(
                    {
                        "aspect": index,
                        "status": "reserved_parent",
                        "support_chunk": row["chunk_id"],
                        "parent_id": p.chunk_id,
                    }
                )
                break
        else:
            decisions.append({"aspect": index, "status": "unresolved_gate_or_budget"})
    selected_ids = {r["chunk_id"] for r in chosen}
    order = chosen + [dict(r) for r in candidates if r["chunk_id"] not in selected_ids]
    result, trace = pack_parent_context(
        hierarchy, order, question, top_k=top_k, max_chars=max_chars
    )
    trace["aspect_selection"] = {
        "policy": VERSION,
        "original_candidate_ranks": candidates,
        "selection_anchor_order": order,
        "decisions": decisions,
        "relevance_gate": "original R1 pool and aspect rank<=5",
        "support_status": "relevance heuristic, not verified factual completeness",
        "reserved_source_chars": cost,
    }
    return result, trace
