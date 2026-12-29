"""Synthetic contrasts for the two-way guard. The original meeting stays immutable."""

import json
from copy import deepcopy
from random import Random
from unittest.mock import patch

import pytest

from meeting_agent.studio import claim_guard, clause_policy
from meeting_agent.studio import support_alignment as alignment
from meeting_agent.studio import support_conflicts as flips
from meeting_agent.studio import support_policy as choices
from meeting_agent.studio import support_scope as opinions


def meeting(first, second="确认收到。", third="下一项。", fourth="继续讨论。"):
    return [
        dict(id=f"s{i}", speaker=k, text=line)
        for i, (k, line) in enumerate(
            zip(("杨清", "孙林", "杨清", "周禾"), (first, second, third, fourth), strict=True), 1
        )
    ]


def run(turns, claim, refs=("s1",), strict=False, balanced=False):
    blob = deepcopy(turns)
    reply = {"items": [dict(refs=list(refs), text=claim)]}
    with patch.object(clause_policy, "GUARD", "adaptive"):
        claim_guard.check_result(
            "ask", reply, turns, strict_evidence=strict, balanced_evidence=balanced
        )
    assert blob == turns
    assert reply["claim_checks"]["attempts"] == 0
    if not reply["items"]:
        assert claim not in json.dumps(reply, ensure_ascii=False)
    return reply


def test_bit_alignment_equals_reference_dynamic_program():
    rng = Random(233)
    for _ in range(90):
        a, b = ("".join(rng.choices("设施更换Ａ验收换测☀", k=rng.randrange(60))) for _ in range(2))
        line = [0] * (len(b) + 1)
        for x in a:
            previous = line
            line = [0]
            for i, y in enumerate(b):
                line.append(previous[i] + 1 if x == y else max(previous[i + 1], line[-1]))
        assert alignment.subsequence(a, alignment.index(b)) == line[-1] / max(1, len(a))


def test_different_labels_and_real_speakers_have_identical_relative_losses():
    local = meeting("周三安排仓库清扫。", "新一轮抽检已完成，暂未发现问题。")
    refs = ["s1", "s2"]
    statement = "杨清表示新一轮抽检已完成。"
    original = deepcopy(local)
    norm, pattern = choices.normalized(local, statement)
    assert pattern == "发言人A表示新一轮抽检已完成。"
    assert [a["text"] for a in norm] == [a["text"] for a in local]
    assert alignment.measure(local, refs, statement)[0]["lost_speaker"] == 1
    assert alignment.measure(norm, refs, pattern)[0]["lost_speaker"] == 1
    fields, points = alignment.measure(local, ["s1"], statement)
    assert fields["outside"] > 0.9 and {p["cited"] for p in points} == {True, False}
    for p in points:
        t = next(v for v in local if v["id"] == p["ref"])
        assert 0 <= p["start"] < p["end"] <= len(t["text"])
    assert not any(value in str(fields) + str(points) for value in ("杨清", "孙林", "仓库", "抽检"))
    assert local == original
    assert choices.normalized(local, "孙林推荐杨清参加。") == (local, "孙林推荐杨清参加。")
    local[0]["text"] = "孙林将汇报此事。"
    assert choices.normalized(local, statement) == (local, statement)


@pytest.mark.parametrize(
    "source,bad,good",
    [
        (
            "筹备组向采购组提交季度报告。",
            "采购组向筹备组提交季度报告。",
            "筹备组向采购组提交季度报告。",
        ),
        (
            "后勤部负责清点库存，培训部负责整理教案。",
            "培训部负责清点库存。",
            "后勤部负责清点库存。",
        ),
        (
            "物料的供应商是北河厂；车辆的供应商是海澄厂。",
            "供应商包括物料、车辆。",
            "供应商包括北河厂、海澄厂。",
        ),
        ("敬请关注后续安排。", "公司将关注后续安排。", "敬请关注后续安排。"),
    ],
)
def test_role_swap_has_a_cited_witness_and_is_not_echoed(source, bad, good):
    rows = meeting(source)
    marks = flips.contrast(rows, ["s1"], bad)
    assert marks and all(a["ref"] == "s1" and a["cited"] for a in marks)
    assert not flips.contrast(rows, ["s1"], good)
    reply = run(rows, bad)
    assert reply["withheld"] and reply["total"] == 0
    assert not run(rows, bad, strict=True)["items"]


def test_secondary_evidence_can_defeat_a_putative_swap():
    a, b = "筹备组向采购组提交季度报告。", "采购组向筹备组提交季度报告。"
    rows = meeting(a, b)
    assert not flips.contrast(rows, ["s1", "s2"], b)
    assert not flips.contrast(rows, ["s1"], b.replace("提交", "发送"))
    assert not flips.contrast(rows, ["s1"], "是否" + b)
    assert not flips.contrast(rows, ["s1"], "采购组可能向筹备组提交季度报告。")
    assert not flips.contrast(rows, ["s1", "s1"], b)
    assert not flips.contrast(rows, ["s9"], b)
    rows[-1]["part"] = 1
    assert not flips.contrast(rows, ["s1"], b)
    assert not choices.assess(rows, ["s1"], b)


def test_opinion_must_keep_negation_units_owner_and_all_conditions():
    src = meeting("我认为符合标准的产品不需要额外复检，也不应该复检。")
    valid = "杨清认为符合标准的产品无需额外复检。"
    assert opinions.view(valid, src[0])
    assert run(src, valid)["items"]
    for bad in (
        valid.replace("无需", "需要"),
        valid.replace("符合标准的", ""),
        valid.replace("杨清", "周禾"),
        valid + "大家都同意。",
        valid.replace("认为", "承诺"),
    ):
        assert not opinions.view(bad, src[0])
    for line in (
        "我认为符合标准的产品可能不需要额外复检。",
        "我认为符合标准的产品不需要额外复检，但要先报备。",
        "我认为符合标准的产品不需要额外复检？",
        "我认为符合标准的产品不需要额外复检。此结论撤回。",
    ):
        assert not opinions.view(valid, meeting(line)[0])
    assert not opinions.view(
        "杨清表示金额两万的设备无需替换。", meeting("我认为金额两万元的设备不需要替换。")[0]
    )


def test_a_low_score_cannot_lift_direct_conflicts():
    rows = meeting("研发组负责检查设备。", "审核组负责签批表单。")
    prior = ("exchange_speaker", {"route": {"action": "withhold"}})
    with patch.object(choices, "evaluate", return_value=-99):
        assert (
            choices.review(
                rows, ["s1", "s2"], "审核组负责检查设备。", prior, mode="adaptive", strict=False
            )
            is prior
        )
        assert (
            choices.review(
                rows, ["s1", "s2"], "审核组负责检查设备。", prior, mode="adaptive", strict=True
            )
            is prior
        )
        assert (
            choices.review(
                rows, ["s1"], "研发组负责检查设备。", prior, mode="adaptive", strict=True
            )
            is prior
        )
    assert not choices.assess(rows, ["s1"], "改写" * 407)
    assert not choices.assess(rows, ["s1", "s1"], "陈述")
    assert not choices.assess(rows[:2], ["s1"], "陈述")


def test_conditions_and_late_correction_remain_mandatory():
    rows = meeting("这项测试已通过验收。", "更正，这项测试没有通过验收。")
    assert not run(rows, "这项测试已通过验收。")["items"]
    assert not run(meeting("如果客户验收通过，才可以启动结算。"), "客户验收通过，已经启动结算。")[
        "items"
    ]


def test_speaker_alone_never_suffices_for_a_statistical_veto():
    assert choices.route({"x_asking": 1.0}, "owner") is None
    assert choices.route({"x_lost_speaker": 0.85}, "owner") == "voice"
    assert choices.route({"x_does_report": 1.0, "x_support_floor": 0.75}, "owner") is None
    assert choices.route({"retold": 1.0, "x_weak_answer": 1.0}, "assumption") is None
    assert choices.route({"x_outside": 0.9, "x_weak_answer": 0.93}, "gap") == "outside"


@pytest.mark.parametrize("link", ["用以", "因此", "目的是", "旨在"])
def test_statistical_gate_cannot_hide_a_disjoint_review_finding(link):
    first = "设备组完成了场馆改造"
    second = "运营部着手制作开业海报"
    rows = meeting(first + "。", "谈谈下一项。", second + "。")
    refs = ["s1", "s3"]
    source = deepcopy(rows)
    fused = first + "，" + link + second + "。"
    with patch.object(choices, "evaluate", return_value=-100):
        verdict = choices.review(rows, refs, fused, None, mode="adaptive", strict=False)
        assert verdict[0] == "exchange_join"
        assert verdict[1]["route"]["action"] == "withhold"
        assert [v["ref"] for v in verdict[1]["review_evidence"]] == refs
        assert not choices.review(
            rows, refs, first + "。" + second + "。", None, mode="adaptive", strict=False
        )
        assert rows == source
    rows[2]["text"] = link + second + "。"
    proof = choices.assess(rows, refs, fused)
    assert not proof or not proof.fields.get("two_sources")


def test_no_sentence_level_restoration_in_a_hypothesis_or_retracted_quote():
    first = meeting("如果拆除展板，才能开展验收。")
    for s in ("可以验收了。", "准备开始验收。", "展板已经拆除。"):
        prior = ("exchange_condition", {"route": {"action": "withhold"}})
        assert choices.review(first, ["s1"], s, prior, mode="adaptive", strict=False) is prior
    with patch.object(choices, "evaluate", return_value=-20):
        prior = ("exchange_join", {"route": {"action": "withhold"}, "review_evidence": []})
        t = meeting("由于原料短缺停产。", "本季度营业收入增加。")
        assert (
            choices.review(
                t,
                ["s1", "s2"],
                "原料短缺导致本季度营业收入增加。",
                prior,
                mode="adaptive",
                strict=False,
            )
            is prior
        )
