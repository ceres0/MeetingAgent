"""Constructed participant contrasts, independent of the natural holdout."""

import pytest

from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio.claim_guard import check_result
from tests.studio.test_exchange_check import turns
from tests.studio.test_path_review import review


@pytest.mark.parametrize(
    ("a", "b", "claim"),
    [
        ("技术组", "法务组", "核对合同附件"),
        ("制作部", "客户部", "确认印刷清单"),
        ("甲方", "乙方", "向银行提交资料"),
        ("财务部门", "采购部门", "清点验收记录"),
    ],
)
def test_contrast_preserves_the_object_and_compares_the_assignee(a, b, claim):
    data = turns(("主持人", f"{a}负责{claim}。"), ("总经理", f"{b}负责统计返修件。"))
    assert review(data, "12", f"{a}接下来负责{claim}。") in ("notice", "clear")
    switched = f"{b}接下来负责{claim}。"
    signals = roles.observed(data, ["t1", "t2"], switched)
    assert any(x.kind == "owner" and x.confidence == 2 for x in signals)
    # Existing higher priority checks retain their original explanation.
    assert review(data, "12", switched) in ("actor", "exchange_speaker")
    both = turns(("主持人", f"{a}负责{claim}。"), ("总经理", f"{b}负责{claim}。"))
    assert review(both, "12", f"{b}负责{claim}。") == "revision"
    result = {"items": [{"refs": ["t1", "t2"], "text": f"{b}负责{claim}。"}]}
    check_result("ask", result, both)
    held = result["withheld"][0]
    assert held["issue"] == "revision" and not result["items"]
    assert held["route"]["action"] == "withhold"
    assert [x["ref"] for x in held["review_evidence"]] == ["t1", "t2"]
    assert "共同负责" in held["route"]["detail"]
    assert review(both, "12", f"{b}负责{claim}。", True) == "revision"
    both[1]["text"] = f"更正，改由{b}负责{claim}。"
    assert not roles.parallel(both, {"t1": 0, "t2": 1}, ["t1", "t2"], f"{a}负责{claim}。")


def test_actor_is_not_a_location_or_the_object_of_a_passive_verb():
    data = turns(("供应商", "我们是渠道服务商，通过总包商向厂商交付。"), ("采购部", "了解。"))
    assert review(data, "1", "我们通过渠道服务商向厂商交付。") == "notice"
    assert review(data, "1", "我们通过渠道服务商向厂商交付。", True) == "exchange_speaker"
    data = turns(("主办方", "作品被技术组审核。"), ("审核人", "收到。"))
    assert review(data, "1", "主办方审核技术组。") == "notice"
    assert review(data, "1", "主办方审核技术组。", True) == "exchange_speaker"
    assert review(data, "1", "技术组审核作品。") in ("notice", "clear")


def test_a_topic_in_a_question_can_be_resolved_by_a_followup():
    pairs = turns(("发言人甲", "投资人是否承诺注资？"), ("发言人乙", "还需要看合同。"))
    assert review(pairs, "12", "投资人已经同意注资。") == "notice"
    assert review(pairs, "12", "投资人已经同意注资。", True) == "exchange_position"
    pairs[1]["text"] = "是的，他们同意注资。"
    assert review(pairs, "12", "投资人同意注资。") in ("notice", "clear")
    data = turns(("提问方", "甲企业和乙企业可以合作吗？"), ("答复方", "双方正在讨论联合开发。"))
    assert review(data, "2", "甲企业与乙企业协同开发还在讨论。") in ("notice", "clear")


def test_business_scope_transfer_and_compatible_speaker_alias():
    data = turns(("分析师", "智能制造行业仍处于转型过渡阶段。"), ("主管", "我们已经开始了。"))
    assert review(data, "1", "公司处于转型过渡阶段。") == "notice"
    assert review(data, "1", "公司处于转型过渡阶段。", True) == "exchange_speaker"
    assert review(data, "1", "该行业仍处于转型过渡阶段。") in ("notice", "clear")
    data = turns(("采购组", "我们将对国内核心客户开展价格协商。"), ("客户代表", "好。"))
    assert review(data, "1", "采购组将对国内核心客户开展价格协商。") in ("notice", "clear")


def test_question_only_cooperation_and_unwarranted_consensus():
    data = turns(("秦嘉", "可以考虑周五发布新版本。"), ("林俞", "先不着急。"))
    wording = "各方认为周五发布新版本最合适。"
    assert roles.observed(data, ["t1"], wording)[0].kind == "group"
    assert review(data, "1", wording) in ("qualifier_plan", "exchange_position")
    data[0]["text"] = "我们一致认为周五发布新版本最合适。"
    assert not any(
        x.kind == "group" for x in roles.observed(data, ["t1"], "各方认为周五发布新版本最合适。")
    )
    data = turns(("主持", "计划和运营部一起策划。"), ("邱月", "是否应该叫「清风行动」？"))
    assert review(data, "1", "未来将和清风行动结合。") == "notice"
    assert review(data, "1", "未来将和清风行动结合。", True) == "exchange_position"


def test_reiterating_a_reason_does_not_license_an_unrelated_consequence():
    data = turns(
        ("秦嘉", "毕竟预算有限，我们先做园区绿化。"),
        ("余力", "时间还很多。"),
        ("秦嘉", "预算只能保证现有设备。"),
        ("秦嘉", "毕竟预算有限。"),
    )
    info = (
        "exchange_join",
        {
            "route": {"detail": roles.WHY["bridge"][1]},
            "review_evidence": [
                {"ref": "t1", "start": 2, "end": 6, "kind": "cause", "cited": True},
                {"ref": "t3", "start": 6, "end": 10, "kind": "effect", "cited": True},
            ],
        },
    )
    refs = ["t1", "t3", "t4"]
    assert roles.explained(info, data, refs, "由于预算有限，先做园区绿化，现有设备继续使用。")
    assert not roles.explained(info, data, refs, "由于预算有限，调整养老金。")
    assert not roles.explained(info, data, refs[:2], "由于预算有限，先做园区绿化。")


@pytest.mark.parametrize("balanced", [False, True])
def test_advisory_neither_withdraws_nor_creates_a_reference(balanced):
    data = turns(("主持", "计划和运营部一起策划。"), ("同事", "是否应该叫「清风行动」？"))
    record = {"text": "未来将和清风行动结合。", "refs": ["t1"]}
    result = {"items": [dict(record)]}
    check_result("ask", result, data, balanced_evidence=balanced)
    assert result["items"] == [record] and not result.get("withheld")
    assert result["claim_checks"]["attempts"] == 0
    warning = result["claim_advice"][0]
    assert warning["route"]["action"] == "remind"
    assert warning["route"]["mode"] == ("balanced" if balanced else "auto")
    assert warning["refs"] == ["t1"] and warning["review_evidence"][0]["cited"] is False
    assert warning["review_evidence"][0]["ref"] == "t2"
    assert record["text"] not in str(warning)


def test_role_probe_does_not_consume_another_meeting_or_supersede_prior_notices():
    from meeting_agent.studio.claim_guard import _multi_turn

    data = turns(("主持", "计划和运营部一起策划。"), ("同事", "是否应该叫「清风行动」？"))
    args = (data, {"t1": 0, "t2": 1}, ["t1"], "未来将和清风行动结合。")
    assert _multi_turn(*args, strict=False, balanced=False, earlier="causal") is None
    data[1]["part"] = "another"
    assert _multi_turn(*args, strict=False, balanced=False, earlier=None) is None
    assert _multi_turn(*args, strict=True, balanced=False, earlier=None) is None
