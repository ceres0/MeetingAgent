"""Independently audit fixed budget passages and exact matched-child controls."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean

from audit_source_topic_retrieval import check_report

ARMS = ("source_refined_v31", "matched_coarse_finechildren", "budget_passages_finechildren")


def audit_budgeted(path):
    audit = check_report(path)
    report = json.loads(path.read_text())
    assert tuple(report["protocol"]["arms"]) == ARMS
    config = report["protocol"]["passage_config"]
    assert config["target_parent_chars"] == 6000 // 6 == 1000
    assert config["max_parent_chars"] == min(report["protocol"]["refined_config"]["max_parent_chars"], 1000 + 1000 // 2) == 1500
    builds = {(b["source_meeting_id"], b["arm"]): b for b in report["builds"]}
    identifiers = report["registration"]["selected_meeting_ids"]
    parents_by_meeting = {}
    for identifier in identifiers:
        original, matched, fine = [builds[identifier, arm] for arm in ARMS]
        assert original["parent_intervals_sha256"] == matched["parent_intervals_sha256"]
        assert matched["children_sha256"] == fine["children_sha256"]
        logical = original["chunking"]["canonical_topic_spans"]
        spans = fine["chunking"]["canonical_topic_spans"]
        assert logical == fine["chunking"]["logical_region_spans"]
        cursor = 0
        for span in spans:
            assert span["char_start"] == cursor
            assert 0 < span["char_end"] - span["char_start"] <= 1500
            assert sum(p["char_start"] <= span["char_start"] < span["char_end"] <= p["char_end"] for p in logical) == 1
            cursor = span["char_end"]
        assert cursor == fine["chunking"]["source_characters"]
        assert fine["chunking"]["children_crossing_parent_boundaries"] == 0
        parents_by_meeting[identifier] = spans
    links = 0
    for row in report["cases"]:
        matched, fine = row["arms"][ARMS[1]], row["arms"][ARMS[2]]
        assert matched["candidate_ranking_sha256"] == fine["candidate_ranking_sha256"]
        def indexed_records(result):
            return [{key: value for key, value in c.items() if key != "parent_id"} for c in result["candidate_source_contexts"]]
        assert indexed_records(matched) == indexed_records(fine)
        for child in fine["candidate_source_contexts"]:
            containing = [p for p in parents_by_meeting[row["source_meeting_id"]] if p["char_start"] <= child["char_start"] < child["char_end"] <= p["char_end"]]
            assert len(containing) == 1
            parent = containing[0]
            key = f"source-budget-passage-v1:{row['source_meeting_id']}:{parent['char_start']}:{parent['char_end']}:p"
            assert child["parent_id"] == "p_bp1_" + hashlib.sha256(key.encode()).hexdigest()[:24]
            links += 1
    positive = [r for r in report["cases"] if r["answerable"]]
    for comparison in report["paired_comparisons"].values():
        before, after = comparison["before"], comparison["after"]
        assert comparison["wins"] == [r["case_id"] for r in positive if not r["arms"][before]["context_all_evidence"] and r["arms"][after]["context_all_evidence"]]
        assert comparison["losses"] == [r["case_id"] for r in positive if r["arms"][before]["context_all_evidence"] and not r["arms"][after]["context_all_evidence"]]
    audit.update(matched_ranking_cases_checked=len(report["cases"]), candidate_parent_links_checked=links)
    audit["checks"] += ["exact same fine indexed children and ranking for both return views",
                        "same macro parents for original and matched child partition control",
                        "fixed 1000 target and 1500 cap derived from return contract",
                        "lossless fine parent partitions nested inside unchanged semantic regions"]
    return audit


def render(report, audit):
    positive = [r for r in report["cases"] if r["answerable"]]
    lines = ["# 从返回预算推导父段落粒度", "",
             "## 固定规则与对照", "",
             "将议题／语义宏区域和真正返回给 LLM 的父段落分开。固定目标为 `6000÷6=1000` 字符，上限为目标加 50% 即 `1500` 字符；其余 v3.1 语义权重采用独立边界 DEV 配置。该规则在本轮查询前冻结，未根据 QA 结果选择大小。",
             "在原宏区域内切出预算父段落，再生成完整包含的子块。为排除子块变化的干扰，同一批新子块分别通过原宏父块和预算父段落返回；这两组强制使用相同候选与排序。",
             "", "## 结果", "",
             "| 指标 | 原 v3.1 宏父块／原子块 | 宏父块／新子块 | 预算段落／同批新子块 |", "|---|---:|---:|---:|"]
    for label, metric in (("实际完整证据覆盖", "context_all_evidence"), ("候选完整证据覆盖", "candidate_all_evidence"), ("忽略预算的可达完整覆盖", "reachable_parent_all_evidence")):
        vals = [sum(r["arms"][arm][metric] for r in positive) for arm in ARMS]
        lines.append(f"| {label} | " + " | ".join(f"{v}/{len(positive)}" for v in vals) + " |")
    for label, metric, style in (("平均证据段覆盖", "context_span_recall", ".1%"), ("平均返回字符（可回答题）", "context_chars", ".0f")):
        vals = [mean(r["arms"][arm][metric] for r in positive) for arm in ARMS]
        lines.append(f"| {label} | " + " | ".join(f"{v:{style}}" for v in vals) + " |")
    lines += ["", "## 逐项归因", ""]
    for name, label in (("child_partition", "只改子块"), ("return_granularity", "只改返回父块粒度（主要对照）"), ("end_to_end", "合并改动")):
        comparison = report["paired_comparisons"][name]
        lines.append(f"- {label}：完整覆盖改善 {len(comparison['wins'])} 题、退化 {len(comparison['losses'])} 题。")
    lines += ["", f"全部 {audit['arm_result_count']} 个结果通过独立指标复算；{audit['matched_ranking_cases_checked']} 道问题的两种返回视图索引内容和排名完全一致；校验 {audit['candidate_parent_links_checked']} 条候选到父块的包含关系。",
              "", "## 限制", "",
              "- 这仍是已检查过的 6 会、12 可回答题和 6 负例回归，不能当作盲测泛化。",
              "- 原始源文本和所有标注保持不变；不进行答案模型调用。负例上下文量不代表拒答准确率。",
              "- 预算规则固定后没有搜索其他尺寸；语义边界、子块切分和返回粒度的影响分别呈现。",
              "- 忽略预算的可达证据仅用于定位问题，实际返回覆盖才是下游结果。",
              "", "## 复核材料", "",
              "`reports/chunking-source-budgeted/` 保存源码、预注册、真实源标注、所有候选与返回原文、成对比较和独立审计。", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--markdown", type=Path, required=True)
    args = parser.parse_args()
    audit = audit_budgeted(args.report)
    with args.audit.open("x", encoding="utf-8") as handle:
        json.dump(audit, handle, indent=2)
        handle.write("\n")
    with args.markdown.open("x", encoding="utf-8") as handle:
        handle.write(render(json.loads(args.report.read_text()), audit))
    print(json.dumps(audit))


if __name__ == "__main__":
    main()
