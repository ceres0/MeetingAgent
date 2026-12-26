"""Supplement frozen reranker experiments with explicit source Recall@K and MRR.

Read-only analysis: no algorithm changes, inference, network or re-ranking.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from meeting_agent.retrieval_metrics import (
    PROTOCOL,
    aggregate,
    complete,
    merge_spans,
    ranked_metrics,
)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    with path.open("x") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")


def paired_interval(rows, arm, layer, field, seed=20260916, iterations=5000):
    def value(r, method):
        metrics = r["methods"][method][layer]
        if field.startswith("recall@"):
            return metrics["at_k"][field.split("@")[1]]["recall"]
        if field == "all_evidence@20":
            return float(metrics["at_k"]["20"]["all_evidence"])
        if field == "mrr_full_item@20":
            return metrics["rr_full_item_at_20"]
        raise ValueError(field)

    grouped = {}
    for row in rows:
        grouped.setdefault(row["source_group_id"], []).append(value(row, arm) - value(row, "B0"))
    keys = sorted(grouped)
    rng = random.Random(seed)
    samples = []
    for _ in range(iterations):
        values = [v for key in rng.choices(keys, k=len(keys)) for v in grouped[key]]
        samples.append(mean(values))
    samples.sort()
    return {
        "delta": mean(v for vs in grouped.values() for v in vs),
        "ci95": [samples[int(0.025 * (iterations - 1))], samples[int(0.975 * (iterations - 1))]],
        "groups": len(keys),
        "method": "paired source-group bootstrap, question-weighted macro, percentile interval",
        "seed": seed,
        "iterations": iterations,
        "interpretation": "descriptive; small reused samples, multiple comparisons, no adjusted significance claim",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", type=Path, default=Path("reports/dependency-repair-v1/b0-replay")
    )
    parser.add_argument("--experiment", type=Path, default=Path("reports/reranker-v1"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[1]
    inputs = [
        args.baseline / "cases.jsonl",
        args.experiment / "evaluation/per_question.jsonl",
        args.experiment / "evaluation/summary.json",
        args.experiment / "jobs.json",
    ]
    data_paths = [
        root / "data/local/meeting-corpus/evaluation" / name
        for name in ("hybrid-qa-v1.json", "chunking-core-holdout-v2.json")
    ]
    source_groups = {}
    for path in data_paths:
        dataset = json.loads(path.read_text())
        for m in dataset["meetings"]:
            source_groups[m["meeting_id"]] = m["group_id"]
    inputs += data_paths
    manifest = {
        "protocol": PROTOCOL,
        "frozen_at": datetime.now(UTC).isoformat(),
        "input_sha256": {
            str(p.relative_to(root) if p.is_absolute() else p): sha(p) for p in inputs
        },
        "definitions": {
            "K": "original ranked child positions, including positions that expand to an already seen parent; min(K,n) when fewer candidates",
            "recall": "whole gold source spans covered by union of prefix source intervals / all gold spans for the question",
            "MRR_full_item": "reciprocal first rank where ONE item covers a whole gold span; no hit=0; exclude no-gold questions",
            "MRR_overlap": "separate loose diagnostic: first single item with any positive-length gold overlap",
            "legacy_prefix_first_complete_MRR": "reciprocal earliest prefix whose union completes any gold; NOT standard single-item MRR",
            "all_evidence": "all gold source intervals fully covered; not factual/semantic judgment",
            "parents": "union of source parents intersecting each hit child, without context budget; distinct parents not reranked",
            "macro": "mean of per-question recalls over answerable questions",
            "micro": "covered gold count / total gold count",
            "abstain": "all recall/MRR scores null, excluded from denominator; no relevance/abstention judgment",
            "final": "existing returned spans, <=6000 raw source chars and <=6 units, unchanged score",
        },
        "ks": [5, 10, 20],
        "depth": 20,
        "inference_calls": 0,
        "network_calls": 0,
        "fresh_holdout": False,
        "code_sha256": {
            str(p.relative_to(root)): sha(p)
            for p in [Path(__file__).resolve(), root / "src/meeting_agent/retrieval_metrics.py"]
        },
    }
    dump(args.output / "manifest.json", manifest)
    (args.output / "source").mkdir()
    for p in [Path(__file__).resolve(), root / "src/meeting_agent/retrieval_metrics.py"]:
        (args.output / "source" / p.name).write_bytes(p.read_bytes())
    experiment = {r["question_id"]: r for r in map(json.loads, inputs[1].read_text().splitlines())}
    records = []
    cache = {}
    with (args.output / "per_question.jsonl").open("x") as out:
        for line in inputs[0].read_text().splitlines():
            case = json.loads(line)
            qid = case["question_id"]
            mid = case["meeting_id"]
            if mid not in cache:
                h = json.loads((args.baseline / "hierarchies" / f"{mid}.json").read_text())
                assert hashlib.sha256(h["transcript"].encode()).hexdigest() == h["source_sha256"]
                for label in ("children", "parents"):
                    cursor = 0
                    for chunk in h[label]:
                        assert (
                            chunk["char_start"] == cursor
                            and chunk["text"]
                            == h["transcript"][chunk["char_start"] : chunk["char_end"]]
                        )
                        cursor = chunk["char_end"]
                    assert cursor == len(h["transcript"])
                cache[mid] = h
            h = cache[mid]
            children = {c["chunk_id"]: c for c in h["children"]}
            gold = [(g["char_start"], g["char_end"]) for g in case["gold_spans"]]
            for g in case["gold_spans"]:
                assert h["transcript"][g["char_start"] : g["char_end"]] == g["quote"]
            methods = {
                name: [r["chunk_id"] for r in arm["candidate_ranks"]]
                for name, arm in experiment[qid]["arms"].items()
            }
            methods["BM25"] = case["routes"][0]["bm25_ids"]
            methods["dense"] = case["routes"][0]["dense_ids"]
            row = {
                "question_id": qid,
                "meeting_id": mid,
                "source_group_id": source_groups[mid],
                "group": case["group"],
                "answerable": bool(gold),
                "gold_spans": case["gold_spans"],
                "methods": {},
                "final_context": {},
            }
            for name, ids in methods.items():
                assert len(ids) == len(set(ids)) and all(i in children for i in ids)
                child_items = [[(children[i]["char_start"], children[i]["char_end"])] for i in ids]
                parent_items = [
                    [
                        (p["char_start"], p["char_end"])
                        for p in h["parents"]
                        if p["char_start"] < children[i]["char_end"]
                        and children[i]["char_start"] < p["char_end"]
                    ]
                    for i in ids
                ]
                row["methods"][name] = {
                    "candidate_ids": ids,
                    "child": ranked_metrics(gold, child_items),
                    "parent": ranked_metrics(gold, parent_items),
                }
                if name in experiment[qid]["arms"]:
                    old = experiment[qid]["arms"][name]
                    for layer, legacy in [
                        ("child", "candidate_child_coverage"),
                        ("parent", "parent_union_coverage"),
                    ]:
                        assert (
                            row["methods"][name][layer]["at_k"]["20"]["recall"]
                            == old[legacy]["span_recall"]
                        )
                        assert (
                            row["methods"][name][layer]["at_k"]["20"]["all_evidence"]
                            == old[legacy]["complete"]
                        )
                    final = [
                        (s["char_start"], s["char_end"]) for s in old["metrics"]["source_spans"]
                    ]
                    assert len(final) <= 6 and sum(b - a for a, b in final) <= 6000
                    flags = [complete(g, final) for g in gold]
                    assert flags == [s["complete"] for s in old["metrics"]["spans"]]
                    row["final_context"][name] = {
                        "all_evidence": all(flags) if gold else None,
                        "macro_span_recall": mean(flags) if gold else None,
                        "complete_gold_count": sum(flags),
                        "unique_chars": sum(b - a for a, b in merge_spans(final)),
                        "chars": sum(b - a for a, b in final),
                        "source_spans": old["metrics"]["source_spans"],
                        "O3_status": old["O3"]["status"],
                    }
            for layer in ("child", "parent"):
                assert (
                    row["methods"]["B0"][layer]["at_k"]["20"]["recall"]
                    == row["methods"]["R1_fused20"][layer]["at_k"]["20"]["recall"]
                )
            union_ids = list(dict.fromkeys(methods["BM25"] + methods["dense"]))
            union_children = [
                (children[i]["char_start"], children[i]["char_end"]) for i in union_ids
            ]
            union_parents = [
                (p["char_start"], p["char_end"])
                for p in h["parents"]
                if any(p["char_start"] < b and a < p["char_end"] for a, b in union_children)
            ]
            row["route_union_ceiling"] = {"candidate_count": len(union_ids)}
            for name, sp in [("child", union_children), ("parent", union_parents)]:
                flags = [complete(g, sp) for g in gold]
                row["route_union_ceiling"][name] = {
                    "recall": mean(flags) if gold else None,
                    "all_evidence": all(flags) if gold else None,
                    "unique_chars": sum(b - a for a, b in merge_spans(sp)),
                }
            records.append(row)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = {}
    intervals = {}
    for group in ("regression", "used_validation"):
        all_rows = [r for r in records if r["group"] == group]
        positive = [r for r in all_rows if r["answerable"]]
        summary[group] = {
            "question_count": len(all_rows),
            "answerable_count": len(positive),
            "gold_count": sum(len(r["gold_spans"]) for r in positive),
            "methods": {},
            "final_context": {},
        }
        for method in records[0]["methods"]:
            summary[group]["methods"][method] = {
                layer: aggregate([r["methods"][method][layer] for r in all_rows])
                for layer in ("child", "parent")
            }
        for method in ("B0", "R1_fused20", "R2_route_union"):
            f = [r["final_context"][method] for r in positive]
            summary[group]["final_context"][method] = {
                "complete_count": sum(v["all_evidence"] for v in f),
                "macro_span_recall": mean(v["macro_span_recall"] for v in f),
                "micro_span_recall": sum(v["complete_gold_count"] for v in f)
                / summary[group]["gold_count"],
                "mean_chars": mean(v["chars"] for v in f),
                "O3_feasible": sum(v["O3_status"] == "feasible" for v in f),
            }
        summary[group]["route_union_ceiling"] = {
            layer: {
                "macro_recall": mean(r["route_union_ceiling"][layer]["recall"] for r in positive),
                "all_evidence_count": sum(
                    r["route_union_ceiling"][layer]["all_evidence"] for r in positive
                ),
            }
            for layer in ("child", "parent")
        }
        intervals[group] = {
            method: {
                layer: {
                    field: paired_interval(positive, method, layer, field)
                    for field in (
                        "recall@5",
                        "recall@10",
                        "recall@20",
                        "mrr_full_item@20",
                        "all_evidence@20",
                    )
                }
                for layer in ("child", "parent")
            }
            for method in ("R1_fused20", "R2_route_union")
        }
    dump(args.output / "summary.json", {"status": "completed", "groups": summary})
    dump(args.output / "paired-intervals.json", intervals)
    with (args.output / "per_question_comparison.csv").open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "question_id",
                "group",
                "answerable",
                "method",
                "layer",
                "Recall@5",
                "Recall@10",
                "Recall@20",
                "RR_full_item@20",
                "legacy_prefix_completion_RR@20",
                "AllEvidence@5",
                "AllEvidence@10",
                "AllEvidence@20",
            ]
        )
        for r in records:
            for name, method in r["methods"].items():
                for layer in ("child", "parent"):
                    v = method[layer]
                    w.writerow(
                        [r["question_id"], r["group"], r["answerable"], name, layer]
                        + [v["at_k"][str(k)]["recall"] for k in (5, 10, 20)]
                        + [v["rr_full_item_at_20"], v["prefix_first_complete_rr_at_20"]]
                        + [v["at_k"][str(k)]["all_evidence"] for k in (5, 10, 20)]
                    )
    print(
        json.dumps(
            {
                g: {
                    m: {
                        layer: {
                            "recall": [s["at_k"][str(k)]["macro_recall"] for k in (5, 10, 20)],
                            "MRR": s["mrr_full_item_at_20"],
                            "all20": s["at_k"]["20"]["all_evidence_count"],
                        }
                        for layer, s in layers.items()
                    }
                    for m, layers in group["methods"].items()
                }
                for g, group in summary.items()
            }
        )
    )


if __name__ == "__main__":
    main()
