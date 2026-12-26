"""Source-coordinate retrieval metrics, independent of retrieval and model code.

Recall uses union coverage of required source intervals. Standard full-evidence
MRR requires ONE ranked item to cover at least one whole gold span; prefix
completion RR is separate because several partial items can complete a span.
Each item is a list of source intervals: a child or its parent expansion.
"""

from __future__ import annotations

from statistics import mean

PROTOCOL = "source-evidence-retrieval-metrics-v1"


def merge_spans(spans):
    merged = []
    for start, end in sorted(spans):
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise ValueError("source spans must be nonempty zero-based half-open integer intervals")
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def complete(span, covered):
    start, end = span
    return any(low <= start < end <= high for low, high in merge_spans(covered))


def ranked_metrics(gold, items, *, ks=(5, 10, 20), depth=20):
    if (
        type(depth) is not int
        or depth < 1
        or any(type(k) is not int or not 1 <= k <= depth for k in ks)
    ):
        raise ValueError("cutoffs must be positive integers within observed depth")
    if len(set(gold)) != len(gold):
        raise ValueError("duplicate gold spans are not independent evidence")
    merge_spans(gold)
    for item in items:
        merge_spans(item)
    observed = items[:depth]
    first_single = None
    first_overlap = None
    completion = [None] * len(gold)
    curve = []
    prefix = []
    for rank in range(1, depth + 1):
        item = observed[rank - 1] if rank <= len(observed) else []
        if item:
            if first_single is None and any(complete(g, item) for g in gold):
                first_single = rank
            if first_overlap is None and any(a < d and c < b for a, b in gold for c, d in item):
                first_overlap = rank
        prefix = merge_spans([*prefix, *item])
        flags = [complete(g, prefix) for g in gold]
        for i, flag in enumerate(flags):
            if flag and completion[i] is None:
                completion[i] = rank
        curve.append(
            {
                "k": rank,
                "observed_items": min(rank, len(observed)),
                "complete_gold_count": sum(flags),
                "gold_count": len(gold),
                "recall": sum(flags) / len(gold) if gold else None,
                "all_evidence": all(flags) if gold else None,
                "unique_source_chars": sum(b - a for a, b in prefix),
                "distinct_source_units": len({span for unit in observed[:rank] for span in unit}),
            }
        )
    found = [r for r in completion if r is not None]
    all_rank = max(found) if gold and len(found) == len(gold) else None
    return {
        "gold_count": len(gold),
        "observed_candidate_count": len(observed),
        "at_k": {str(k): curve[k - 1] for k in ks},
        "curve": curve,
        "rr_full_item_at_20": (1 / first_single if first_single else 0.0) if gold else None,
        "first_full_item_rank": first_single,
        "rr_overlap_at_20": (1 / first_overlap if first_overlap else 0.0) if gold else None,
        "prefix_first_complete_rr_at_20": (1 / min(found) if found else 0.0) if gold else None,
        "all_evidence_completion_rank": all_rank,
        "all_evidence_completion_rr_at_20": (1 / all_rank if all_rank else 0.0) if gold else None,
        "evidence_completion_ranks": completion,
        "mean_evidence_completion_rr_at_20": mean(1 / r if r else 0 for r in completion)
        if gold
        else None,
    }


def aggregate(rows):
    positives = [r for r in rows if r["gold_count"]]
    if not positives:
        return {
            "answerable_count": 0,
            "excluded_no_gold_count": len(rows),
            "at_k": {},
            "mrr_full_item_at_20": None,
        }
    result = {
        "answerable_count": len(positives),
        "excluded_no_gold_count": len(rows) - len(positives),
        "gold_span_count": sum(r["gold_count"] for r in positives),
        "at_k": {},
    }
    for k in positives[0]["at_k"]:
        subset = [r["at_k"][k] for r in positives]
        result["at_k"][k] = {
            "macro_recall": mean(s["recall"] for s in subset),
            "micro_recall": sum(s["complete_gold_count"] for s in subset)
            / sum(s["gold_count"] for s in subset),
            "all_evidence_count": sum(s["all_evidence"] for s in subset),
            "all_evidence_rate": mean(s["all_evidence"] for s in subset),
            "mean_unique_source_chars": mean(s["unique_source_chars"] for s in subset),
            "mean_distinct_source_units": mean(s["distinct_source_units"] for s in subset),
        }
    for output, field in [
        ("mrr_full_item_at_20", "rr_full_item_at_20"),
        ("mrr_overlap_at_20", "rr_overlap_at_20"),
        ("legacy_prefix_first_complete_mrr_at_20", "prefix_first_complete_rr_at_20"),
        ("mean_all_evidence_completion_rr_at_20", "all_evidence_completion_rr_at_20"),
        ("mean_evidence_completion_rr_at_20", "mean_evidence_completion_rr_at_20"),
    ]:
        result[output] = mean(r[field] for r in positives)
    return result
