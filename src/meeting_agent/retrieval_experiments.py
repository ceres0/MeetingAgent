"""Explicitly opt-in source-only reranking policies; no gold or case IDs accepted."""

from __future__ import annotations

import math

from meeting_agent.chunk_context import _content
from meeting_agent.local_reranker import rank_by_scores
from meeting_agent.query_retrieval import _question_clauses
from meeting_agent.retrieval import _fusion_tokens


def question_facets(question):
    clauses = _question_clauses(question)
    if len(clauses) < 2:
        return [question]
    if len(clauses) > 3:
        clauses = clauses[:2] + ["; ".join(clauses[2:])]
    return [question + "\nFocus on this part: " + clause for clause in clauses]


def balanced_facet_order(candidates, facet_scores):
    """Round-robin distinct children across explicit question facets; no parent dedup."""
    if not facet_scores:
        raise ValueError("at least one facet score map required")
    lists = [
        rank_by_scores(candidates, scores, limit=max(1, len(candidates))) for scores in facet_scores
    ]
    cursors = [0] * len(lists)
    seen = set()
    result = []
    while len(result) < len(candidates):
        for facet, rows in enumerate(lists):
            while cursors[facet] < len(rows) and rows[cursors[facet]]["chunk_id"] in seen:
                cursors[facet] += 1
            if cursors[facet] < len(rows):
                row = rows[cursors[facet]]
                seen.add(row["chunk_id"])
                cursors[facet] += 1
                result.append(
                    row
                    | {
                        "rank": len(result) + 1,
                        "selected_by_facet": facet,
                        "facet_rank": row["rank"],
                    }
                )
    return result


def _role(text):
    lower = text.casefold()
    for role, cues in [
        ("withdrawal", ("withdraw", "retract", "撤回", "取消之前")),
        ("correction", ("correction", "actually", "更正", "纠正", "不是", "不对")),
        ("confirmation", ("finally", "final decision", "confirmed", "最终", "最后决定", "确认")),
    ]:
        if any(cue in lower for cue in cues):
            return role
    return "other"


def diverse_order(candidates, scores, children, vectors, *, relevance_weight=0.8):
    """Fixed MMR over original candidates, no deletion; distinct correction roles protected.

    Sigmoid maps logits to bounded utility, not calibrated relevance probability.
    Similarity is existing BGE source-vector cosine, not human equivalence labels.
    """
    if not 0 <= relevance_weight <= 1:
        raise ValueError("weight outside [0,1]")
    rank_by_scores(candidates, scores, limit=max(1, len(candidates)))
    ids = [r["chunk_id"] for r in candidates]
    if set(ids) != set(vectors) or any(i not in children for i in ids):
        raise ValueError("missing authorized source vectors")
    norms = {i: math.sqrt(sum(v * v for v in vectors[i])) for i in ids}
    if any(not math.isfinite(n) or n == 0 for n in norms.values()):
        raise ValueError("invalid vector")
    if len({len(v) for v in vectors.values()}) > 1:
        raise ValueError("dimension mismatch")
    relevance = {
        i: (
            1 / (1 + math.exp(-scores[i]))
            if scores[i] >= 0
            else math.exp(scores[i]) / (1 + math.exp(scores[i]))
        )
        for i in ids
    }
    roles = {i: _role(children[i].text) for i in ids}

    def similarity(a, b):
        if roles[a] != roles[b] and (
            "other" not in (roles[a], roles[b]) or roles[a] != "other" or roles[b] != "other"
        ):
            return 0.0
        return max(
            0.0,
            min(
                1.0,
                sum(x * y for x, y in zip(vectors[a], vectors[b], strict=True))
                / (norms[a] * norms[b]),
            ),
        )

    chosen = []
    rows = []
    while len(chosen) < len(ids):
        options = []
        for index, key in enumerate(ids):
            if key in chosen:
                continue
            redundancy = max((similarity(key, previous) for previous in chosen), default=0)
            value = relevance_weight * relevance[key] - (1 - relevance_weight) * redundancy
            options.append((-value, index, key, redundancy))
        neg, index, key, red = min(options)
        chosen.append(key)
        rows.append(
            {
                "chunk_id": key,
                "rank": len(rows) + 1,
                "score": scores[key],
                "initial_rank": candidates[index].get("rank", index + 1),
                "selection_utility": -neg,
                "redundancy": red,
                "relation_role": roles[key],
            }
        )
    return rows


def source_body_terms(text):
    return set(_fusion_tokens("\n".join(_content(line) for line in text.splitlines())))
