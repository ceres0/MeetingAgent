"""Independent standard-library bitset audit of source Recall/MRR prefix metrics."""

import argparse
import json
from pathlib import Path


def union_length(intervals):
    events = []
    for low, high in intervals:
        events.extend(((low, 1), (high, -1)))
    depth = 0
    previous = 0
    total = 0
    for position, change in sorted(events):
        if depth:
            total += position - previous
        depth += change
        previous = position
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=Path("reports/reranker-metrics-v1"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base = Path("reports/dependency-repair-v1/b0-replay/hierarchies")
    cache = {}
    count = 0
    prefix_count = 0
    totals = {}
    for row in map(json.loads, (args.report / "per_question.jsonl").read_text().splitlines()):
        mid = row["meeting_id"]
        if mid not in cache:
            cache[mid] = json.loads((base / f"{mid}.json").read_text())
        h = cache[mid]
        by_id = {c["chunk_id"]: c for c in h["children"]}
        gold = [(g["char_start"], g["char_end"]) for g in row["gold_spans"]]
        full = [(1 << (b - a)) - 1 for a, b in gold]
        for method, data in row["methods"].items():
            for layer in ("child", "parent"):
                items = []
                for cid in data["candidate_ids"]:
                    c = by_id[cid]
                    items.append(
                        [(c["char_start"], c["char_end"])]
                        if layer == "child"
                        else [
                            (p["char_start"], p["char_end"])
                            for p in h["parents"]
                            if p["char_start"] < c["char_end"] and c["char_start"] < p["char_end"]
                        ]
                    )
                expected = data[layer]
                prefix = [0] * len(gold)
                completion = [None] * len(gold)
                first = None
                overlap = None
                all_spans = []
                for rank in range(1, 21):
                    spans = items[rank - 1] if rank <= len(items) else []
                    item_mask = []
                    for a, b in gold:
                        mask = 0
                        for low, high in spans:
                            left, right = max(a, low), min(b, high)
                            if left < right:
                                mask |= ((1 << (right - left)) - 1) << (left - a)
                        item_mask.append(mask)
                    if first is None and any(m == f for m, f in zip(item_mask, full, strict=True)):
                        first = rank
                    if overlap is None and any(item_mask):
                        overlap = rank
                    prefix = [a | b for a, b in zip(prefix, item_mask, strict=True)]
                    flags = [a == b for a, b in zip(prefix, full, strict=True)]
                    for i, flag in enumerate(flags):
                        if flag and completion[i] is None:
                            completion[i] = rank
                    all_spans.extend(spans)
                    entry = expected["curve"][rank - 1]
                    assert entry["complete_gold_count"] == sum(flags)
                    assert entry["recall"] == (sum(flags) / len(flags) if flags else None)
                    assert entry["all_evidence"] == (all(flags) if flags else None)
                    assert entry["unique_source_chars"] == union_length(all_spans)
                    assert entry["distinct_source_units"] == len(set(all_spans))
                    prefix_count += 1
                assert expected["rr_full_item_at_20"] == (
                    (1 / first if first else 0) if gold else None
                )
                assert expected["rr_overlap_at_20"] == (
                    (1 / overlap if overlap else 0) if gold else None
                )
                assert completion == expected["evidence_completion_ranks"]
                known = [r for r in completion if r is not None]
                legacy = (1 / min(known) if known else 0) if gold else None
                assert expected["prefix_first_complete_rr_at_20"] == legacy
                if gold:
                    totals.setdefault((row["group"], method, layer), []).append(expected)
                count += 1
    summary = json.loads((args.report / "summary.json").read_text())["groups"]
    for (group, method, layer), records in totals.items():
        actual = summary[group]["methods"][method][layer]
        assert (
            abs(
                actual["mrr_full_item_at_20"]
                - sum(r["rr_full_item_at_20"] for r in records) / len(records)
            )
            < 1e-12
        )
        for k in ("5", "10", "20"):
            assert (
                abs(
                    actual["at_k"][k]["macro_recall"]
                    - sum(r["at_k"][k]["recall"] for r in records) / len(records)
                )
                < 1e-12
            )
            assert actual["at_k"][k]["all_evidence_count"] == sum(
                r["at_k"][k]["all_evidence"] for r in records
            )
    result = {
        "status": "passed",
        "case_method_layer_checks": count,
        "prefix_checks": prefix_count,
        "method": "independent integer bitsets for gold coverage and event sweep for unique characters; standard library only",
        "scope": "numerical source-span metric audit, not human semantic relevance labeling",
    }
    with args.output.open("x") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
