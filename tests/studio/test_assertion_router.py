"""Counterexamples for attribution, implied purpose, direction and soft recovery."""

import json
from copy import deepcopy
from unittest.mock import patch

import pytest

from meeting_agent.studio import assertion_join, claim_guard, clause_policy
from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import assertion_proofs as proof
from meeting_agent.studio import assertion_router as router
from tests.studio.test_exchange_check import turns


def table():
    return turns(
        ("提问方", "物流工作需要返工吗？"),
        ("答复方", "仓储调整力度不断加强，促进了环节优化，提高了售后服务质量。"),
        ("采购员", "采购人员完成托盘替换。"),
        ("物流", "物流团队下周复核。"),
    )


def test_same_references_do_not_justify_new_relationship():
    t = table()
    first = "采购人员完成托盘替换"
    second = "物流团队下周复核"
    refs = ["t3", "t4"]
    assert not assertion_join.independent(t, refs, first + "。" + second + "。")
    assert not assertion_join.independent(t, refs, first + "，是否为了" + second + "？")
    for phrase in ("用以", "从而", "旨在", "目的是", "因此"):
        rewritten = first + "，" + phrase + second + "。"
        evidence = assertion_join.independent(t, refs, rewritten)
        assert [v["ref"] for v in evidence] == refs
        assert [
            row["text"][v["start"] : v["end"]] for row, v in zip(t[2:], evidence, strict=True)
        ] == [first, second]
        result = {"items": [dict(text=rewritten, refs=refs)]}
        with patch.object(clause_policy, "GUARD", "aligned"):
            claim_guard.check_result("ask", result, t)
        assert not result["items"] and result["claim_checks"]["attempts"] == 0
        assert rewritten not in json.dumps(result, ensure_ascii=False)
    t[3]["text"] = "因此" + t[3]["text"]
    assert not assertion_join.independent(t, refs, first + "，因此" + second + "。")


@pytest.mark.parametrize(
    "case", ["speaker", "owner", "conditional", "next", "competing", "revision", "stronger"]
)
def test_a_direct_answer_can_resolve_a_topic_but_not_give_the_questioner_credit(case):
    t = turns(
        ("提问方", "负责人是谁？"),
        ("负责人甲", "是后勤部门。"),
        ("主持人", "后面谁跟进？"),
        ("负责人乙", "尚未安排。"),
    )
    claim = "负责人甲指出负责人是后勤部门。"
    v = proof.reply(t, ["t2"], claim)
    assert v.ref == "t2" and v.start == 0 and v.end == len(t[1]["text"])
    if case == "speaker":
        claim = claim.replace("负责人甲", "负责人乙")
    elif case == "owner":
        claim = claim.replace("后勤", "采购")
    elif case == "conditional":
        t[0]["text"] = "如果延期负责人是谁？"
    elif case == "next":
        t[0], t[1] = t[1], t[0]
    elif case == "competing":
        t[3]["text"] = "是采购部门。"
    elif case == "revision":
        t[1]["part"] = 4
    elif case == "stronger":
        claim = claim.replace("指出", "决定")
    assert not proof.reply(t, ["t2"], claim)


def test_adjacent_question_cannot_lend_a_cause_to_an_unrelated_answer():
    t = table()

    def approved(source, claim="仓储调整推动服务质量。"):
        counter = deepcopy(t[1])
        counter["text"] = source
        at = source.index("服务质量")
        marks = [
            dict(ref="t1", kind="cause", cited=False),
            dict(ref="t2", kind="effect", cited=True, start=at, end=at + 4),
        ]
        return proof.stated_effect([counter], claim, marks)

    assert approved(t[1]["text"]).ref == "t2"
    assert not approved(t[1]["text"].replace("提高", "降低"))
    assert not approved(t[1]["text"].replace("提高", "没有提高"))
    assert not approved(t[1]["text"].replace("提高", "有可能提高"))
    assert not approved(t[1]["text"].replace("提高", "库存部门提高"))
    assert not approved("服务质量提升后，大家进一步加强仓储调整。")
    assert not approved("仓储调整力度加强了。提高了售后服务质量。")
    assert not approved(t[1]["text"], "仓储调整推动服务质量，公司承诺处理索赔。")


def test_preserve_reason_and_effect_direction():
    def certified(sentence, claim):
        row = table()[1] | {"text": sentence}
        begin = sentence.index("复检申请增加")
        points = [
            dict(start=0, end=6, kind="effect", ref="t2", cited=True),
            dict(start=begin, end=begin + 6, kind="cause", ref="t2", cited=True),
        ]
        return proof.reason([row], claim, points)

    source = "等候时间增长主要是复检申请增加。"
    claim = "等候时间增长因复检申请增加。"
    assert certified(source, claim)
    assert not certified(source, "复检申请增加因等候时间增长。")
    assert not certified(source.replace("主要是", "并非因为"), claim)
    assert not certified(source.replace("主要是", "同时"), claim)
    assert not certified(source, claim[:-1] + "，供应商会付款。")


def test_features_have_no_personal_identifiers_and_mark_exact_offsets():
    t = table()
    original = deepcopy(t)
    features, points, _ = router.observations(t, ["t3", "t4"], "物流团队负责完成托盘替换。")
    assert features and points and t == original
    assert all(0 <= x <= 1 and type(x) in (int, float, bool) for x in features.values())
    assert all(s not in str(features) + str(points) for s in ("物流", "托盘", "采购"))
    assert any(p["cited"] for p in points)
    for p in points:
        source = next(z for z in t if z["id"] == p["ref"])
        assert 0 <= p["start"] < p["end"] <= len(source["text"])
    assert not paths.measure(t, ["t3", "t3"], "新项目。")[0]
    assert not paths.measure(t, ["t30"], "新项目。")[0]
    assert not paths.measure(t, ["t3"], "超" * 801)[0]
    t[1]["part"] = 3
    assert not paths.measure(t, ["t3"], "多份文件。")[0]


def test_no_numeric_shortcut_without_diagnostic_and_portable_tree_ties():
    assert router.decision({}, 100, {}) is None
    tree = ("trace_goal", 0.5, 1.0, -2.0)
    a, b = router.evaluate({"trace_goal": 0.5}, {"offset": 2.0, "trace_goal": 1.0}, [tree])
    assert a == 2.5 and b == 1.0
    assert router.combine(a, b, "trees") == 1.0
    assert router.combine(a, b, "linear") == 2.5
    assert router.combine(a, b, "joint") == pytest.approx(1.45)
    assert router.decision({"trace_goal": 1}, 1.5, {"edge": 2.0}) == "remind"
    assert router.decision({"trace_goal": 1}, 2.0, {"edge": 2.0}) == "withhold"
    assert router.decision({"trace_goal": 1}, 1.0, {"edge": 2.0}) is None
