"""Describe the frozen context study without tuning its policy or labels."""

import json
from collections import Counter

from evaluate_cross_parent_context import ROOT, load_inputs
from trace_dependency_experiment import dump

from meeting_agent.retrieval_metrics import aggregate, ranked_metrics


def main():
    cases, hs = load_inputs()
    path = ROOT / "experiment"
    rows = {
        r["question_id"]: r
        for r in map(json.loads, (path / "evaluation/per_question.jsonl").read_text().splitlines())
    }
    jobs = {
        r["question_id"]: r
        for r in json.loads((path / "jobs.json").read_text())["jobs"]
    }
    metrics = {}
    for group in ("regression", "used_validation", "used_validation_v3"):
        metrics[group] = {}
        selected = [c for c in cases if c["group"] == group]
        for arm in ("R1", "within", "cross"):
            child = []
            for case in selected:
                by_id = {c.chunk_id: c for c in hs[case["meeting_id"]].children}
                pool = rows[case["question_id"]]["arms"][arm]["candidate_ranks"]
                child.append(ranked_metrics(
                    [(g["char_start"], g["char_end"]) for g in case["gold_spans"]],
                    [[(by_id[r["chunk_id"]].char_start, by_id[r["chunk_id"]].char_end)] for r in pool],
                ))
            metrics[group][arm] = {
                "child": aggregate(child),
                "parent": aggregate([rows[c["question_id"]]["arms"][arm]["parent_metrics"] for c in selected]),
            }
        # A pure model-input experiment cannot change either depth-20 pool.
        for layer in ("child", "parent"):
            expected = metrics[group]["R1"][layer]["at_k"]["20"]
            for arm in ("within", "cross"):
                assert metrics[group][arm][layer]["at_k"]["20"] == expected
    deltas = Counter()
    pair_tokens = []
    for result in map(json.loads, (path / "inference/scores.jsonl").read_text().splitlines()):
        pair_tokens.extend(p["pair_tokens"] for p in result["pairs"])
    for case in cases:
        qid = case["question_id"]
        original = {c.chunk_id: c.text for c in hs[case["meeting_id"]].children}
        within, cross = [jobs[qid + ":" + a]["documents"] for a in ("within", "cross")]
        deltas["within_changed_input_positions"] += sum(d["text"] != original[d["chunk_id"]] for d in within)
        deltas["cross_changed_input_positions"] += sum(d["text"] != original[d["chunk_id"]] for d in cross)
        deltas["within_cross_changed_input_positions"] += sum(w != c for w, c in zip(within, cross, strict=True))
        arms = rows[qid]["arms"]
        for arm, baseline in (("within", "R1"), ("cross", "R1"), ("cross", "within")):
            key = arm + "_vs_" + baseline
            order = [r["chunk_id"] for r in arms[arm]["candidate_ranks"]]
            original_order = [r["chunk_id"] for r in arms[baseline]["candidate_ranks"]]
            deltas[key + "_order_changed_cases"] += order != original_order
            deltas[key + "_returned_spans_changed_cases"] += arms[arm]["metrics"]["source_spans"] != arms[baseline]["metrics"]["source_spans"]
    dump(ROOT / "metrics.json", {
        "groups": metrics, "changes": dict(deltas), "max_model_pair_tokens": max(pair_tokens),
        "pool_at20_invariant": True,
        "all_datasets_used": True,
        "no_answer_accuracy_or_abstention_evaluation": True,
    })
    lines = ["# 固定候选上下文实验：检索指标", "", "Recall按完整gold区间计数，父块展开不受返回预算限制；MRR要求单个排名项覆盖完整gold。K沿原子块排名计数，不先压缩同父块。20道无gold题从质量聚合中排除。", "", "| 数据 | 方案 | 层 | Recall@5 | Recall@10 | Recall@20 | MRR@20 | All-Evidence@20 |", "|---|---|---|---:|---:|---:|---:|---:|"]
    for group, arms in metrics.items():
        for arm, layers in arms.items():
            for layer, metric in layers.items():
                recall = [f'{metric["at_k"][str(k)]["macro_recall"]:.2%}' for k in (5, 10, 20)]
                lines.append(f'| {group} | {arm} | {layer} | ' + " | ".join(recall) + f' | {metric["mrr_full_item_at_20"]:.4f} | {metric["at_k"]["20"]["all_evidence_count"]}/{metric["answerable_count"]} |')
    (ROOT / "metric-tables.md").write_text("\n".join(lines) + "\n")
    print(dict(deltas))


if __name__ == "__main__":
    main()
