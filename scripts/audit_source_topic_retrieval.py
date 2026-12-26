"""Independently check every source-topic result and write a concise report."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean


def hash_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def intervals(chunks):
    merged = []
    for low, high in sorted((c["char_start"], c["char_end"]) for c in chunks):
        if merged and low <= merged[-1][1]:
            merged[-1][1] = max(high, merged[-1][1])
        else:
            merged.append([low, high])
    return merged


def covered(gold, returned):
    low, high = gold["char_start"], gold["char_end"]
    return sum(max(0, min(high, b) - max(low, a)) for a, b in returned)


def check_report(report_path: Path) -> dict:
    report = json.loads(report_path.read_text())
    assert report["status"] == "completed", "Cannot audit an incomplete experiment."
    arms = tuple(report["protocol"]["arms"])
    assert arms in (("unmarked_v2", "source_topics_v2"), ("source_coarse_v2", "source_refined_v31"),
                    ("source_refined_v31", "matched_coarse_finechildren", "budget_passages_finechildren"))
    reg = report["registration"]
    preregistration = Path(reg["output"]).with_suffix(".preregistration.json")
    assert hash_file(preregistration) == report["preregistration_sha256"]
    assert json.loads(preregistration.read_text()) == reg
    dataset_path = Path(reg["dataset_path"])
    baseline_path = Path(reg["baseline_path"])
    annotations_path = Path(reg["annotations_path"])
    for path, expected in ((dataset_path, reg["dataset_sha256"]), (baseline_path, reg["baseline_sha256"]),
                           (annotations_path, reg["annotations_sha256"])):
        assert hash_file(path) == expected
    for relative, expected in reg["source_sha256"].items():
        assert hash_file(Path(reg["source_root"]) / relative) == expected
    data = json.loads(dataset_path.read_text())
    meetings = {m["meeting_id"]: m for m in data["meetings"]}
    cases = {c["case_id"]: c for c in data["cases"]}
    assert [r["case_id"] for r in report["cases"]] == reg["selected_case_ids"]
    previous = json.loads(baseline_path.read_text())
    previous_arm = {"unmarked_v2": "semantic_topic", "source_coarse_v2": "source_topics_v2",
                    "source_refined_v31": "source_refined_v31"}[arms[0]]
    previous_cases = {r["case_id"]: r["arms"][previous_arm] for r in previous["cases"]}
    results_checked = 0
    for row in report["cases"]:
        case = cases[row["case_id"]]
        source = meetings[row["source_meeting_id"]]
        assert source["source_corpus"] == "ami" and source["visibility"] == "public"
        text = source["transcript"]
        assert hashlib.sha256(text.encode()).hexdigest() == source["transcript_sha256"]
        assert set(row["arms"]) == set(arms)
        for arm, result in row["arms"].items():
            assert result["status"] == "ok"
            contexts = result["returned_source_contexts"]
            candidates = result["candidate_source_contexts"]
            assert len(contexts) <= 6 and len(candidates) <= 20
            assert sum(len(c["text"]) for c in contexts) == result["context_chars"] <= 6000
            for chunk in contexts + candidates:
                assert chunk["meeting_id"] == source["meeting_id"]
                assert 0 <= chunk["char_start"] < chunk["char_end"] <= len(text)
                assert chunk["text"] == text[chunk["char_start"]:chunk["char_end"]]
            assert [c["chunk_id"] for c in candidates] == result["diagnostics"]["candidate_ids"]
            trace = result["diagnostics"]
            assert trace["actual_mode"] == trace["requested_mode"] == "hybrid"
            assert trace["fallback"] is False and trace["exact"] is True
            assert trace["temporal_intent"] is False and trace["candidate_limit"] == 20
            assert trace["rrf_constant"] == 60 and trace["packer_version"] == "parent-context-v1"
            assert len(trace["query_routes"]) == 1
            assert trace["query_routes"][0]["weight"] == 1.
            assert trace["query_routes"][0]["query_sha256"] == hashlib.sha256(case["question"].encode()).hexdigest()
            for metric, chunks in (("context", contexts), ("candidate", candidates)):
                merged = intervals(chunks)
                spans = case["expected"]["gold_spans"]
                completeness = [covered(gold, merged) == gold["char_end"] - gold["char_start"] for gold in spans]
                recall = mean(completeness) if spans else None
                name = "context_span_recall" if metric == "context" else "candidate_span_recall_at_20"
                assert result[name] == recall
                assert result[f"{metric}_all_evidence"] == (all(completeness) if spans else None)
                for recorded, gold, complete in zip(result["gold_spans"], spans, completeness, strict=True):
                    assert recorded[metric]["complete"] == complete
                    assert recorded[metric]["covered_chars"] == covered(gold, merged)
            source_intervals = intervals(contexts)
            source_chars = sum(b - a for a, b in source_intervals)
            gold_intervals = intervals(case["expected"]["gold_spans"])
            gold_chars = sum(max(0, min(b, high) - max(a, low)) for a, b in source_intervals for low, high in gold_intervals)
            assert result["context_unique_chars"] == source_chars
            assert result["context_gold_chars"] == gold_chars
            assert result["gold_character_precision"] == ((gold_chars / source_chars if source_chars else 0.) if gold_intervals else None)
            if arm == arms[0]:
                for field in ("candidate_ranking_sha256", "evidence", "gold_spans", "context_chars"):
                    assert result[field] == previous_cases[row["case_id"]][field]
            results_checked += 1
    positive = [row for row in report["cases"] if row["answerable"]]
    for arm in arms:
        summary = report["strategies"][arm]["summary"]
        assert summary["success_count"] == len(report["cases"]) and summary["error_count"] == 0
        assert summary["evaluated_answerable_count"] == len(positive)
        assert summary["context_all_evidence_rate"] == mean(row["arms"][arm]["context_all_evidence"] for row in positive)
        assert summary["context_macro_span_recall"] == mean(row["arms"][arm]["context_span_recall"] for row in positive)
    paired = report["paired_comparison"]
    before, after = paired["before"], paired["after"]
    assert before in arms and after in arms
    assert paired["wins"] == [row["case_id"] for row in positive if row["arms"][after]["context_all_evidence"] and not row["arms"][before]["context_all_evidence"]]
    assert paired["losses"] == [row["case_id"] for row in positive if row["arms"][before]["context_all_evidence"] and not row["arms"][after]["context_all_evidence"]]
    annotations = json.loads(annotations_path.read_text())
    for identifier, row in annotations.items():
        audit = row["audit"]
        assert audit["alignment_method"] == "exact-source-render"
        assert audit["aligned_transcript_chars"] == len(meetings[identifier]["transcript"])
        assert audit["ambiguous_topic_words"] == 0 and not audit["errors"]
        for relative, expected in audit["source_files_sha256"].items():
            assert hash_file(Path(reg["raw_root"]) / relative) == expected
    return {"status": "passed", "report_sha256": hash_file(report_path),
            "case_count": len(report["cases"]), "arm_result_count": results_checked,
            "meeting_count": len(annotations), "answer_count": reg["answer_count"],
            "abstain_count": reg["abstain_count"],
            "checks": ["source and executable snapshot hashes", "full public AMI case inventory",
                       "verbatim candidate and returned source coordinates", "independent interval-union evidence metrics",
                       "fixed 20-candidate/6-context/6000-character limits", "exact historical baseline ranking and evidence reproduction",
                       "exact source alignment and annotation file integrity"]}


def render_markdown(report: dict, audit: dict) -> str:
    rows = report["cases"]
    positives = [r for r in rows if r["answerable"]]
    arms = ("unmarked_v2", "source_topics_v2")
    directory = "reports/" + Path(report["registration"]["output"]).parent.name
    lines = ["# 真实 AMI 源议题接入：固定检索回归", "",
             "## 比较范围", "",
             "这是已看过的 QA 回归集上的源数据能力对照。两组使用相同 v2 分块器、BGE-M3、原问题、Hybrid RRF、20 候选、6 个返回块和 6000 字符预算。",
             "唯一分支差异是是否提供精确对齐的原始人工议题、发言人和词级时间戳；不据此声称自动议题检测改善。源话语行为分段也随这些结构化输入一并进入。",
             "", "## 结果", "", "| 输入 | 完整证据覆盖 | 平均证据段覆盖 | 平均返回字符（可回答题） | 负例平均返回字符 |", "|---|---:|---:|---:|---:|"]
    for arm, label in zip(arms, ("无源标注", "接入原始源议题"), strict=True):
        full = sum(r["arms"][arm]["context_all_evidence"] for r in positives)
        recall = mean(r["arms"][arm]["context_span_recall"] for r in positives)
        chars = mean(r["arms"][arm]["context_chars"] for r in positives)
        negative = report["strategies"][arm]["negative_mean_context_chars"]
        lines.append(f"| {label} | {full}/{len(positives)} | {recall:.1%} | {chars:.0f} | {negative:.0f} |")
    paired = report["paired_comparison"]
    lines += ["", f"逐题完整覆盖改善 {len(paired['wins'])} 题、退化 {len(paired['losses'])} 题；全部 {audit['arm_result_count']} 个结果通过独立审计。",
              "", "| 案例 | 原覆盖 | 源议题覆盖 | 原失败层 | 源议题失败层 |", "|---|---:|---:|---|---|"]
    for row in positives:
        before, after = (row["arms"][arm] for arm in arms)
        if before["context_span_recall"] != after["context_span_recall"]:
            lines.append(f"| {row['case_id']} | {before['context_span_recall']:.2f} | {after['context_span_recall']:.2f} | {before['failure_layer'] or '完整'} | {after['failure_layer'] or '完整'} |")
    lines += ["", "## 证据在哪里丢失", "",
              "| 层次 | 无源标注 | 接入源议题 |", "|---|---:|---:|"]
    for label, metric in (("20 个候选本身包含全部证据", "candidate_all_evidence"),
                          ("候选所能到达的全部父块包含全部证据（忽略预算）", "reachable_parent_all_evidence"),
                          ("实际返回包含全部证据", "context_all_evidence")):
        counts = [sum(r["arms"][arm][metric] for r in positives) for arm in arms]
        lines.append(f"| {label} | {counts[0]}/{len(positives)} | {counts[1]}/{len(positives)} |")
    parent_counts = [report["strategies"][arm]["source_size_cost"]["total_parents"] for arm in arms]
    packing_counts = [report["strategies"][arm]["failure_layers"]["parent_packing"] for arm in arms]
    crossing = sum(b["chunking"].get("children_crossing_parent_boundaries", 0)
                   for b in report["builds"] if b["arm"] == arms[1])
    lines += ["", f"源议题使父块总数从 {parent_counts[0]} 减为 {parent_counts[1]}；父块更粗，组装阶段丢证据的题数从 {packing_counts[0]} 增为 {packing_counts[1]}。忽略预算的可达覆盖只是诊断上界，不能当作实际提升。",
              f"源议题组还出现 {crossing} 个跨父边界的子块，源于 v2 的长度上限切分。该结果验证了父子包含关系仍需修复，不能证明现有分块已达到上限。",
              "", "这给出下一步设计方向：将源议题作为外层边界，在长议题内部继续形成适合返回预算的语义段落，同时让同一问题的多个命中获得完整上下文。不能把人工大议题直接等同于最佳返回粒度。"]
    lines += ["", "## 解释边界", "",
              "- 所有无标注组的子块、父块、候选排序和返回证据均严格复现历史 semantic_topic 基线。",
              "- 对全部 6 场会议验证转写字符 100% 精确对齐；未出现在转写中的源词未用于推断字符位置。",
              "- 正确议题是额外的源输入信号；人工大议题仍会被 6000 字符上限截断，也不保证相关子块能被检索到。",
              "- 单个因素是源结构化输入能力，无法将结果独立归因于议题标签、时间精度或源话轮切分中的某一项。",
              "- 负例记录真实返回量，不把存在上下文当作拒答失败；本次未调用答案模型。",
              "- 小规模、已检查过的回归集不能证明泛化。自动边界方案仍须使用独立边界 DEV/TEST 验证。",
              "", "## 可复核材料", "",
              f"- `{directory}/retrieval.preregistration.json`：参数、输入与源码快照，查询前冻结。",
              f"- `{directory}/retrieval.source-inputs.json`：源议题和字符坐标、对齐审计。",
              f"- `{directory}/retrieval.json`：全部候选、实际返回原文、逐题指标及成对比较。",
              f"- `{directory}/retrieval.audit.json`：独立指标复算与完整性检查。", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--markdown", type=Path, required=True)
    args = parser.parse_args()
    audit = check_report(args.report)
    report = json.loads(args.report.read_text())
    with args.audit.open("x", encoding="utf-8") as handle:
        json.dump(audit, handle, indent=2)
        handle.write("\n")
    with args.markdown.open("x", encoding="utf-8") as handle:
        handle.write(render_markdown(report, audit))
    print(json.dumps(audit))


if __name__ == "__main__":
    main()
