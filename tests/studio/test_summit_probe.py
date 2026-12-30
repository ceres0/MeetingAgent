"""Regression examples for counterfactual verification. No model or network required."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    byline_check,
    chain_review,
    claim_guard,
    clause_policy,
    probe_weights,
    separate_evidence,
)
from meeting_agent.studio import (
    probe_policy as policy,
)
from meeting_agent.studio import (
    support_probe as probe,
)
from scripts.public_eval import summit_affiliation as controlled
from scripts.public_eval import summit_checks as checks


def discussion():
    return [
        dict(id=f"t{i}", speaker=who, text=text)
        for i, (who, text) in enumerate(
            [
                ("主持人", "这两家门店的服务有哪些变化？"),
                ("陈悦（锦帆门店）", "我们在郊区门店增加即时预约功能，为用户提供夜间维修服务。"),
                ("记者", "那贵公司的物流有什么调整？"),
                ("卢叶（远航仓储）", "近期完成了海外仓储中心的运力调整，提高备货周转效率。"),
            ],
            1,
        )
    ]


def ask(turns, refs, text):
    doc = {"items": [dict(text=text, refs=refs)]}
    with patch.object(clause_policy, "GUARD", "investigate"):
        claim_guard.check_result("ask", doc, turns)
    assert doc["claim_checks"]["attempts"] == 0
    return doc


def test_distinguish_a_correct_quote_with_a_swapped_company_from_a_correct_signature():
    rows = discussion()
    true = "陈悦（锦帆门店）说：「" + rows[1]["text"] + "」"
    fake = true.replace("锦帆门店", "远航仓储")
    before = deepcopy(rows)
    assert ask(rows, ["t2"], true)["items"]
    doc = ask(rows, ["t2"], fake)
    assert not doc["items"] and fake not in str(doc)
    note = doc["withheld"][0]
    assert note["issue"] == "exchange_speaker"
    assert note["refs"] == ["t2"]
    assert [(v["ref"], v["cited"]) for v in note["review_evidence"]] == [
        ("t2", True),
        ("t4", False),
    ]
    assert before == rows


def test_company_doing_the_work_matters_even_with_both_citations():
    rows = discussion()
    right = "远航仓储近期完成了海外仓储中心的运力调整，提高备货周转效率。"
    assert ask(rows, ["t2", "t4"], right)["items"]
    wrong = right.replace("远航仓储", "锦帆门店")
    assert not ask(rows, ["t2", "t4"], wrong)["items"]
    rows[3]["text"] = "我们提到锦帆门店近期完成了海外仓储中心的运力调整，提高备货周转效率。"
    assert not byline_check.counter(rows, ["t2", "t4"], wrong)
    assert not byline_check.counter(
        rows, ["t2", "t4"], "锦帆门店的客户远航仓储已完成了仓储中心的运力调整。"
    )


def test_never_transfer_a_claim_from_another_document_or_resolve_colliding_speakers():
    rows = discussion()
    statement = "陈悦（远航仓储）指出，门店增加了夜间维修服务。"
    rows[0]["part"] = 1
    assert not byline_check.counter(rows, ["t2"], statement)
    rows[0].pop("part")
    rows[3]["speaker"] = "陈悦（远航仓储）"
    assert not byline_check.counter(rows, ["t2"], statement)
    assert not probe.inspect(rows, ["unregistered"], statement)
    assert not probe.inspect(rows[:2], ["t2"], statement)
    rows[2]["text"] = "问" * 1001
    assert not probe.inspect(rows, ["t2"], statement)


def test_questions_are_not_joint_announcements():
    rows = discussion()
    for i, r in enumerate(rows):
        r["speaker"] = "发言人" + chr(65 + i)
    assert byline_check.counter(rows, ["t2"], "发言人A和B表示，门店会新增服务。")[0] == "role"
    assert not byline_check.counter(rows, ["t2"], "发言人A和B提出了问题。")
    assert not byline_check.counter(rows, ["t2", "t4"], "发言人B和D都分别介绍了变化。")
    assert (
        byline_check.counter(rows, ["t2", "t4"], "发言人B、D分别就物流和预约服务提出了相关问题。")[
            0
        ]
        == "question"
    )
    rows[1]["text"] = "发言人A刚才提到门店会新增服务。"
    assert not byline_check.counter(rows, ["t2"], "发言人A和B表示，门店会新增服务。")


def test_split_anchors_are_not_as_good_as_a_single_explanation():
    rows = discussion()
    claim = "通过增加即时预约功能，提高备货周转效率。"
    a = probe.inspect(rows, ["t2", "t4"], claim)
    assert a.features["max_edge_author"] > 0 and a.features["max_edge_debt"] > 0
    rows[1]["text"] = claim
    b = probe.inspect(rows, ["t2", "t4"], claim)
    assert b.features.get("max_edge_debt", 0) == 0
    assert policy.adjustment({}, 3) == 0
    assert policy.adjustment(a.features, -1) == 0
    assert policy.adjustment(a.features, 2) == 0.5
    assert policy.adjustment({"max_edge_debt": 0.21, "max_edge_strength": 0.41}, 1.4) == 0.35
    assert policy.adjustment({"max_edge_debt": 0.21, "max_edge_strength": 0.11}, 1.4) == 0


def test_probe_distinguishes_supported_and_outside_offsets():
    t = discussion()
    v = probe.inspect(t, ["t2"], "近期完成了海外仓储中心的运力调整。")
    assert v.features["max_content_outside"] > 0.5
    assert {p["cited"] for p in v.evidence} == {False, True}
    for p in v.evidence:
        s = t[int(p["ref"][1:]) - 1]["text"]
        assert s[p["start"] : p["end"]] == s
    assert not probe.atoms("，".join(["已经完成了一项新的任务"] * 46))
    assert probe.atoms("发言人A和B表示，过程还在继续。")[0].names == ("发言人a", "发言人b")
    assert isinstance(policy.margin(v.features, probe_weights.PARAMETERS), float)


@pytest.mark.parametrize("base", [0.85, 1.0, 1.25, 1.75, 2.5])
@pytest.mark.parametrize("change", [0, 0.35, 0.5])
def test_skipping_the_extra_check_has_the_same_verdict_even_on_boundaries(base, change):
    gap = chain_review.NOTICE_GAP
    lo = max(0.5, base - change)
    for score in [
        -1,
        base + 0.1,
        base,
        base - 1e-10,
        base - gap - 0.01,
        lo,
        lo - gap,
        lo - gap - 1e-8,
        lo - 1e-8,
    ]:

        def decide(value, score=score):
            return "stop" if score >= value else "warn" if score >= value - gap else "pass"

        with patch.object(
            policy, "read", return_value=(change, object()) if change else None
        ) as invoke:
            a, b, _ = policy.choose(
                [], [], "", None, "edge", base, lambda *args, score=score: score, gap
            )
            assert a == score and decide(b) == decide(lo)
            assert invoke.called == policy.needed(score, base, gap)
    with patch.object(policy, "read", side_effect=AssertionError):
        assert policy.choose([], [], "", None, "outside", base, lambda *args: 0, gap) == (
            0,
            base,
            None,
        )


def test_a_separate_non_numeric_plan_retains_its_name_and_tentative_status():
    t = discussion()
    t[1]["speaker"] = "陈悦"
    t[1]["text"] = "门店会开通夜间上门维修服务，今后可能在周末提供接送服务。"
    index = {r["id"]: r for r in t}
    claim = "陈悦表示，门店会开通夜间上门维修服务，今后可能在周末提供接送服务。"

    def valid(statement, ref="t4", other="仓库投资增长八成。"):
        items = [dict(text=statement, refs=["t2"]), dict(text=other, refs=[ref])]
        before = deepcopy(items)
        answer = separate_evidence.independent(items, index, 0)
        assert before == items
        return answer

    assert valid(claim)
    assert not valid(claim, "t2")
    assert not valid(claim.replace("陈悦", "陈欢"))
    assert not valid(claim.replace("门店会", "上述门店会"))
    assert not valid(claim.replace("夜间", "每周三次夜间"))
    assert not valid(claim, other=claim + "目标增长一成。")
    assert not valid(claim.replace("可能", "确定").replace("今后", "上月"))
    t[3]["speaker"] = "陈悦（另一个单位）"
    assert not valid(claim)


def test_anonymous_rotation_is_invertible_with_affiliations():
    rows = discussion()
    turns = [
        ["提问A", rows[0]["text"]],
        ["发言人B（锦帆门店）", rows[1]["text"]],
        ["提问C", rows[2]["text"]],
        ["发言人D（远航仓储）", rows[3]["text"]],
    ]
    pairs = controlled.pairs(turns)
    assert len(pairs) == 2 and pairs[0][0:2] == (2, 4)
    x = dict(turns=turns, claim=pairs[0][2][0], refs=[2])
    y = checks.rotate(x)
    assert y["turns"][0][0] == "提问N" and y["claim"].startswith("发言人O（锦帆门店）")
    assert checks.rotate(y)["turns"] == turns
    assert checks.rotate(x | dict(claim="未绑定的发言人K")) is None
    assert checks.rotate(x | dict(claim="发言人B和 D")) is None
