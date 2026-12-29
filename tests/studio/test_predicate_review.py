"""Evidence may support an original answer without providing a nonexistent decision."""

import json
from copy import deepcopy
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    claim_guard,
    clause_policy,
    predicate_pairs,
    predicate_path,
    predicate_relief,
    predicate_weights,
)
from meeting_agent.studio import (
    predicate_review as review,
)


def record(text, tail="下一项。"):
    return [
        dict(speaker=v, id="t" + str(i), text=line)
        for i, (v, line) in enumerate(
            zip(
                ("发言人A", "发言人B", "发言人A", "发言人C"),
                (text, "请接着说。", tail, "谢谢。"),
                strict=True,
            ),
            1,
        )
    ]


def run(
    rows, statement, mode="contextual", *, refs=("t1",), strict=False, balanced=False, verifier=None
):
    snapshot = deepcopy(rows)
    item = dict(text=statement, refs=list(refs))
    result = {"items": [deepcopy(item)]}
    with patch.object(clause_policy, "GUARD", mode):
        claim_guard.check_result(
            "ask",
            result,
            rows,
            verifier=verifier,
            strict_evidence=strict,
            balanced_evidence=balanced,
        )
    assert rows == snapshot
    if result["items"]:
        assert result["items"] == [item] and not result.get("withheld")
    else:
        assert statement not in json.dumps(result, ensure_ascii=False)
    if not verifier:
        assert result["claim_checks"]["attempts"] == 0
    for note in result.get("withheld", []) + result.get("claim_advice", []):
        for p in note.get("review_evidence", []):
            candidate = next(r for r in rows if r["id"] == p["ref"])
            assert 0 <= p["start"] < p["end"] <= len(candidate["text"])
            assert p["cited"] == (p["ref"] in refs)
    return result


def test_minimum_cost_path_cannot_treat_two_independent_turns_like_one_quote():
    rows = list(predicate_path.passages(record("春天启动开发，秋天开始交付。"), ["t1", "t2"]))
    earlier = [1.0, 0.0, 0.0, 0.0, 0.0]
    scores = predicate_path.link(rows, earlier, [0.0, 1.0, 1.0, 1.0, 1.0])
    assert scores[1] > scores[2]
    assert predicate_path.link(rows, [], [1.0] * 5) == [1.0] * 5


@pytest.mark.parametrize("mode", review.MODES)
@pytest.mark.parametrize(
    "source,restated",
    [
        ("公司曾经希望扩大产能，现已完成新车间的安装工作。", "公司已完成新车间的安装工作。"),
        ("公司已完成ERP（企业资源计划管理系统）的上线与测试。", "公司已完成ERP的上线与测试。"),
    ],
)
def test_a_qualified_neighbor_does_not_always_qualify_the_action(source, restated, mode):
    rows = record(source)
    assert not run(rows, restated, "off")["items"]
    result = run(rows, restated, mode)
    assert result["items"] and result["claim_advice"][0]["route"]["action"] == "remind"
    assert result["claim_advice"][0]["review_evidence"][0]["ref"] == "t1"
    assert not run(rows, restated, mode, strict=True)["items"]
    assert not run(rows, restated, mode, balanced=True)["items"]
    assert not run(rows, restated, mode, verifier=object())["items"]


@pytest.mark.parametrize(
    "source,claim",
    [
        ("团队计划完成系统上线和调试。", "团队已完成系统上线和调试。"),
        ("项目投产后预计将提高自动化水平。", "项目投产后将提高自动化水平。"),
        ("这个项目估计会延期交付，但也不一定。", "这个项目会延期交付。"),
        ("客户提出申请，项目组尚未同意。", "项目组已同意。"),
        ("渠道组向项目组提交签收单。", "项目组向渠道组提交签收单。"),
        ("方案已经上线，但仍待平台验收。", "方案已经通过平台验收。"),
        ("合同需要甲方确认，审批后才能进入实施阶段。", "合同已进入实施阶段。"),
    ],
)
def test_a_low_statistical_score_must_not_reverse_a_material_discrepancy(source, claim):
    with patch.object(review, "score", return_value=-30.0):
        assert not run(record(source), claim)["items"]


def test_alternative_quoted_evidence_defeats_a_presumed_stage_mismatch():
    rows = record("产品上线，仍需总部验收。", "产品现已通过总部验收。")
    assert predicate_pairs.contrast(rows, ["t1"], "产品已通过总部验收。")
    assert not predicate_pairs.contrast(rows, ["t1", "t3"], "产品已通过总部验收。")
    assert not predicate_pairs.contrast(rows, ["t1"], "产品仍需总部验收。")


@pytest.mark.parametrize(
    "source,claim",
    [
        (
            "公司研发了风险检测系统，为交通调度提供数据支持。",
            "公司研发风险检测系统，为事故预防提供数据支持。",
        ),
        (
            "公司使用模型做产品质检，同时在评估上游原料供给。",
            "公司用模型做产品质检，旨在提高上游原料供给。",
        ),
    ],
)
def test_unproven_purpose_is_diagnostic_until_strict_or_independently_supported(source, claim):
    rows = record(source)
    result = run(rows, claim)
    assert result["items"] and result["claim_advice"][0]["review_evidence"]
    assert not run(rows, claim, strict=True)["items"]
    assert run(rows, source)["items"]


def test_qualified_target_is_bound_to_the_matching_predicate():
    assert not predicate_relief.recipient_supported(
        ["为维修团队提供开发资料", "为生产部门提供技术支持"], "为维修团队提供技术支持"
    )
    assert predicate_relief.recipient_supported(
        ["为维修团队提供技术支持"], "为维修团队提供技术支持"
    )
    assert not predicate_relief.compatible("这项活动估计会延期", "这项活动会延期")
    assert not predicate_relief.compatible("将来预计会确定新的考核方式", "将来会确定新的考核方式")
    assert not predicate_relief.compatible(
        "公司计划完成ERP（企业资源计划管理系统）的上线", "公司完成ERP的上线"
    )


def test_crossed_recipients_keep_both_source_locations():
    body = "为维修团队提供开发资料，为生产部门提供技术支持。"
    claim = "为维修团队提供技术支持。"
    rows = record(body)
    result = predicate_pairs.contrast(rows, ["t1"], claim)
    assert result and result[0] == "target"
    assert [body[p["start"] : p["end"]] for p in result[1]] == [
        "为维修团队提供开发资料",
        "为生产部门提供技术支持",
    ]
    assert not run(rows, claim, strict=True)["items"]
    assert not predicate_pairs.contrast(rows, ["t1"], "为生产部门提供技术支持。")


def test_paths_are_bounded_and_features_never_contain_names_or_prose():
    text = "发言人A表示生产组已完成配套工具的研发。"
    rows = record("生产组已完成配套工具的研发。")
    observed = review.extract(rows, ["t1"], text)
    assert observed and all(k.isascii() and 0 < v <= 1 for k, v in observed.values.items())
    assert "研发" not in json.dumps(observed.points, ensure_ascii=False)
    assert review.extract(rows, ["t1", "t1"], text) is None
    assert review.extract(rows, ["t7"], text) is None
    assert review.extract(rows, ["t1"], "无" * 801) is None
    rows[3]["part"] = "another"
    assert review.extract(rows, ["t1"], text) is None
    assert not predicate_path.measure(record("子项，" * 160), ["t1"], "上项已经完成。")[0]


def test_monotone_variants_preserve_numerical_priority_and_report_separately():
    assert review.route({"x_cross_target": 1, "purpose": 1}, False) == "purpose"
    assert review.route({"x_cross_target": 1, "purpose": 1}, True) == "summary"
    assert review.route({"x_lost_speaker": 0.4}, True) == "voice"
    for k in review.FAMILIES:
        levels = [predicate_weights.CUTS[m][k] for m in review.MODES]
        assert levels == sorted(levels)
