"""Check source-refined retrieval and independently reconstruct parent containment."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean

from audit_source_topic_retrieval import check_report


def audit_source_refinement(path: Path) -> dict:
    audit = check_report(path)
    report = json.loads(path.read_text())
    assert report["protocol"]["arms"] == ["source_coarse_v2", "source_refined_v31"]
    annotated = json.loads(Path(report["registration"]["annotations_path"]).read_text())
    parent_spans = {}
    for build in report["builds"]:
        if build["arm"] != "source_refined_v31":
            continue
        diagnostics = build["chunking"]
        spans = diagnostics["canonical_topic_spans"]
        assert diagnostics["children_crossing_parent_boundaries"] == 0
        assert len(spans) == build["parent_count"]
        previous = 0
        reference_regions = annotated[build["source_meeting_id"]]["audit"]["reference_regions"]
        # Unlabeled source gaps also remain distinct outer regions; an absent
        # topic label must not be propagated across them by the refinement.
        boundaries = [row["char_start"] for row in reference_regions[1:]]
        for span in spans:
            assert span["char_start"] == previous
            assert span["char_end"] - span["char_start"] <= report["protocol"]["refined_config"]["max_parent_chars"]
            assert not any(span["char_start"] < point < span["char_end"] for point in boundaries)
            previous = span["char_end"]
        assert previous == diagnostics["source_characters"]
        parent_spans[build["source_meeting_id"]] = spans
    checked = 0
    for row in report["cases"]:
        identifier = row["source_meeting_id"]
        for child in row["arms"]["source_refined_v31"]["candidate_source_contexts"]:
            containing = [parent for parent in parent_spans[identifier] if parent["char_start"] <= child["char_start"] < child["char_end"] <= parent["char_end"]]
            assert len(containing) == 1
            parent = containing[0]
            value = f"source-topic-semantic-paragraph-v3.1:{identifier}:{parent['char_start']}:{parent['char_end']}:p"
            assert child["parent_id"] == "p_sr31_" + hashlib.sha256(value.encode()).hexdigest()[:24]
            checked += 1
    audit["candidate_parent_links_checked"] = checked
    audit["checks"] += ["source chapter edges survive every refined parent partition",
                        "lossless capped parent partition", "candidate-to-parent strict containment and deterministic ID"]
    return audit


def render(report, audit):
    arms = report["protocol"]["arms"]
    rows = [r for r in report["cases"] if r["answerable"]]
    lines = ["# 源议题内部的语义段落改进", "",
             "## 改了什么", "",
             "将原始人工议题作为不可跨越的外层边界，在其内部用已由独立边界 DEV 选出的 v3.1 多尺度语义目标形成父段落。随后在父段落与发言交集内生成子块，保证每个子块完整属于一个父块。",
             "原始文本、议题、发言人与时间戳保持一致。两组均使用原问题、BGE-M3、Hybrid RRF、20 候选、6 返回块和 6000 字符，关闭时序扩展与 fallback。",
             "", "## 固定回归结果", "",
             "| 层次 | 整议题父块 v2 | 议题内语义父段落 v3.1 |", "|---|---:|---:|"]
    for label, metric in (("候选完整证据覆盖", "candidate_all_evidence"),
                          ("忽略预算的可达父块完整覆盖", "reachable_parent_all_evidence"),
                          ("实际返回完整证据覆盖", "context_all_evidence")):
        counts = [sum(r["arms"][arm][metric] for r in rows) for arm in arms]
        lines.append(f"| {label} | {counts[0]}/{len(rows)} | {counts[1]}/{len(rows)} |")
    for label, metric, formatter in (("平均证据段覆盖", "context_span_recall", ".1%"),
                                      ("平均返回字符（可回答题）", "context_chars", ".0f")):
        values = [mean(r["arms"][arm][metric] for r in rows) for arm in arms]
        lines.append(f"| {label} | {values[0]:{formatter}} | {values[1]:{formatter}} |")
    parent_counts = [report["strategies"][arm]["source_size_cost"]["total_parents"] for arm in arms]
    crosses = [sum(b["chunking"].get("children_crossing_parent_boundaries", 0) for b in report["builds"] if b["arm"] == arm) for arm in arms]
    lines += [f"| 父块总数 | {parent_counts[0]} | {parent_counts[1]} |",
              f"| 跨父边界子块数 | {crosses[0]} | {crosses[1]} |", "",
              f"逐题完整覆盖改善 {len(report['paired_comparison']['wins'])} 题、退化 {len(report['paired_comparison']['losses'])} 题。全部 {audit['arm_result_count']} 个结果及 {audit['candidate_parent_links_checked']} 个候选到父块的关系通过独立审计。",
              "", "## 逐题变化", "",
              "| 案例 | v2 证据段覆盖 | v3.1 证据段覆盖 | v2 失败层 | v3.1 失败层 |", "|---|---:|---:|---|---|"]
    for row in rows:
        before, after = (row["arms"][arm] for arm in arms)
        if before["context_span_recall"] != after["context_span_recall"]:
            lines.append(f"| {row['case_id']} | {before['context_span_recall']:.2f} | {after['context_span_recall']:.2f} | {before['failure_layer'] or '完整'} | {after['failure_layer'] or '完整'} |")
    lines += ["", "## 如何解释", "",
              "- 这是已检查过的 AMI QA 回归，不是新的盲测；不据此继续调参。",
              "- v3.1 数值参数完全使用独立边界 DEV 胜出配置；本分支未读取 boundary TEST。",
              "- 比较同时涉及父段落形成和随后满足包含关系的子块生成，不能称为只改变返回粒度。",
              "- 忽略预算的可达覆盖只是诊断上界；实际返回才是下游证据覆盖。",
              "- 负例均保留，记录真实上下文量；未调用答案模型，不能推导拒答准确率。",
              "", "## 复核材料", "",
              "`reports/chunking-source-refined/` 包含查询前参数与源码快照、完整源标注、逐题候选和返回原文、指标与独立审计。", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--markdown", type=Path, required=True)
    args = parser.parse_args()
    audit = audit_source_refinement(args.report)
    report = json.loads(args.report.read_text())
    with args.audit.open("x", encoding="utf-8") as handle:
        json.dump(audit, handle, indent=2)
        handle.write("\n")
    with args.markdown.open("x", encoding="utf-8") as handle:
        handle.write(render(report, audit))
    print(json.dumps(audit))


if __name__ == "__main__":
    main()
