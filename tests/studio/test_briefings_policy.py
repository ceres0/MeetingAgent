"""Adversarial examples are invented here. None count as natural blind results."""

import copy
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    claim_guard,
    clause_policy,
    relation_witness,
)
from meeting_agent.studio import (
    premise_map as mapping,
)
from meeting_agent.studio import (
    premise_policy as policy,
)
from scripts.public_eval import briefings_reconstruction as ballots
from scripts.public_eval import briefings_service as service


def conversation(*lines):
    return [
        dict(id="t" + str(i + 1), speaker=name, text=line, part=0)
        for i, (name, line) in enumerate(zip(("方宁", "程薇", "黄舟", "魏黎"), lines, strict=True))
    ]


def answer(lines, text, refs=("t2",), mode="compared", strict=False, balanced=False):
    source = copy.deepcopy(lines)
    r = {"items": [{"text": text, "refs": list(refs)}]}
    with patch.multiple(clause_policy, GUARD=mode, RECOVER=mode != "off"):
        claim_guard.check_result(
            "ask", r, lines, strict_evidence=strict, balanced_evidence=balanced
        )
    assert source == lines
    if r["items"]:
        assert r["items"] == [{"text": text, "refs": list(refs)}]
    for item in r.get("withheld", []) + r.get("claim_advice", []):
        for p in item.get("review_evidence", []):
            turn = next(q for q in lines if q["id"] == p["ref"])
            assert 0 <= p["start"] < p["end"] <= len(turn["text"])
            assert p["cited"] == (p["ref"] in refs)
    return r


def test_exclusive_issuer_is_not_inferred_from_the_last_person_to_speak():
    lines = conversation(
        "星船在研发上重点关注降噪，团队通过声场建模提高准确度。",
        "我们关注现场巡检，计划专门安排技术人员负责设备调试，核对环境的反馈信号。",
        "复核的范围是怎样的？",
        "我们会安排专人。",
    )
    changed = lines[1]["text"].replace("我们", "星船")
    assert answer(lines, changed, mode="traced")["items"]
    assert answer(lines, lines[1]["text"])["items"]
    item = answer(lines, changed)["withheld"][0]
    assert item["issue"] == "exchange_speaker" and item["refs"] == ["t2"]
    assert [(a["ref"], a["cited"]) for a in item["review_evidence"]] == [
        ("t2", True),
        ("t1", False),
    ]
    assert not answer(lines, changed, strict=True)["items"]
    lines[0]["text"] = "星船关注怎样的现场巡检？"
    assert relation_witness.find(lines, ["t2"], changed) is None


def test_later_business_is_not_the_original_investment_goal():
    lines = conversation(
        "为什么选中这家企业？",
        "我们是早期的出资人，五年前他们从事仓储服务，现在开始做工业传感器。我们会关注一家企业的技术、市场和团队经验。",
        "你们更看重什么？",
        "从长期的发展看需要坚持投入。",
    )
    changed = "团队当年出资是为了支持工业传感器业务。"
    assert answer(lines, changed, mode="traced")["items"]
    assert answer(lines, changed)["withheld"][0]["issue"] == "exchange_join"
    assert answer(lines, "这家公司五年前从事仓储服务，现在开始做工业传感器。")["items"]
    lines[1]["text"] = "我们当年出资就是为了支持工业传感器业务。现在开始量产工业传感器。"
    assert relation_witness.find(lines, ["t2"], changed) is None
    assert answer(lines, changed)["items"]


def test_joint_statement_with_literal_names_and_nonoverlapping_predicates():
    lines = conversation(
        "我没有承诺放宽账期。我们支持在物流上加强合作。",
        "我们重点关注研发与测试，也会考虑新增渠道。",
        "大家的意见如何？",
        "还要讨论。",
    )
    text = "方宁和程薇都认为自己没有承诺放宽账期，且重点关注研发与测试。"
    assert answer(lines, text, ("t1", "t2"), mode="traced")["items"]
    assert not answer(lines, text, ("t1", "t2"))["items"]
    assert answer(lines, "方宁表示没有承诺放宽账期。程薇说会考虑新增渠道。", ("t1", "t2"))["items"]
    lines[1]["text"] = "我也同意刚才的说法。这一点我们意见一致。"
    assert relation_witness.find(lines, ["t1", "t2"], text) is None


def test_near_copy_cannot_add_an_approved_assignee():
    lines = conversation(
        "青年活动该怎么做？",
        "我觉得在线活动有很好的机会让年轻读者来体验文学，我们希望通过角色互动提供沉浸式体验。如果能够满足年轻读者的互动需求，就能给整个行业带来一些积极的反馈和新的启发。",
        "怎么判断效果？",
        "我们还在研究。",
    )
    text = "程薇提出在线活动有希望通过审批，已确认下周由技术部负责角色互动的试点。"
    assert answer(lines, text)["withheld"][0]["issue"] == "exchange_speaker"
    assert not policy.reconsider(lines, ["t2"], text, "modality", None)
    assert not relation_witness.find(lines, ["t2"], "是否已确认下周由技术部负责角色互动的试点？")
    assert answer(
        lines, "程薇提出在线活动有潜力通过角色互动提供沉浸式体验，满足年轻读者的互动需求。"
    )["items"]


def test_sense_appeals_require_both_rephrasings_and_retained_support():
    assert policy.substitute("门店有机会通过远程培训提高交付质量", "condition") == [
        "门店有机会借助远程培训提高交付质量",
        "门店有机会利用远程培训提高交付质量",
    ]
    lines = conversation(
        "你们的想法是什么？",
        "我们希望通过设备联动和远程培训改善现场体验。门店有机会尝试新的服务方式，给参观者提供沉浸式体验，改善现场沟通的效率。我们希望参观者可以更快地找到需要的说明。",
        "如何改进？",
        "先做调研。",
    )
    for text in (
        "门店有可能通过验收，提供沉浸式体验。",
        "门店有希望通过设备联动覆盖40名顾客。",
        "门店有潜力通过现场试点，已推出沉浸式体验。",
        "门店有机会通过技术评审，提供沉浸式体验。",
    ):
        assert policy.originals(lines, ["t2"], text, "condition") is None
    with patch.object(policy, "score", return_value=-40):
        for issue in ("revision", "actor", "polarity", "commitment", "exchange_credit"):
            assert (
                policy.reconsider(lines, ["t2"], "门店已经通过演示获得项目审批。", issue, None)
                is None
            )
        assert (
            policy.reconsider(
                lines,
                ["t2"],
                "门店有潜力通过改进培训提升体验。",
                "condition",
                ("condition", {"route": {"action": "withhold"}}),
            )
            is None
        )


def test_all_items_need_ordered_support_before_lifting_an_earlier_rejection():
    cited = "我总结三项要求。第一是声音同步,要查延迟。第二是画面清晰,要查分辨率。第三是连接稳定。"
    valid = "应具备声音同步、画面清晰和连接稳定三项要求。"
    assert policy.list_support(valid, cited)
    for wrong in ("传输加密", "自动识别", "声音同步"):
        assert not policy.list_support(valid.replace("连接稳定", wrong), cited)
    assert not policy.list_support(valid.replace("三项", "四项"), cited)


def test_direction_changes_when_source_order_is_reversed():
    assert mapping.direction([[1, 0], [0, 1]]) == 1
    assert mapping.direction([[0, 1], [1, 0]]) == 0.5
    assert mapping.direction([[1], [1]]) == 1
    assert not policy.escalation(mapping.Profile({}, "", ()), 0)
    assert not mapping.terms("发言人A，2。")
    assert "天蓝" not in mapping.terms("天，蓝")
    assert "首席" not in mapping.terms("首。席")


def test_bounded_profiles_do_not_learn_real_names():
    lines = conversation(
        "他们会提供哪些产品？",
        "我们关注数据的安全与合规要求，需要对齐使用规范。",
        "这个安排由谁确认？",
        "由管理层讨论后决定。",
    )
    text = "程薇提出需要对齐数据使用规范。"
    profile = mapping.compare(lines, ["t2"], text)
    assert profile and all(k.isascii() and 0 < v <= 1 for k, v in profile.values.items())
    for refs in ([], ["t2", "t2"], ["other"]):
        assert not mapping.compare(lines, refs, text)
    assert mapping.compare(lines, ["t2"], "长" * 361) is None
    lines[2]["part"] = 1
    assert mapping.compare(lines, ["t2"], text) is None


def test_archived_switches_do_not_leak_into_real_questions():
    before = (
        policy.limit,
        policy.needed,
        dict(policy.GAPS),
        clause_policy.GUARD,
        clause_policy.RECOVER,
    )
    with patch.multiple(clause_policy, GUARD="compared", RECOVER=True):
        for name in service.MODES["candidate"]:
            with service.arm(name):
                if name in service.SUPPORT:
                    assert policy.limit(None) == service.SUPPORT[name]
            assert clause_policy.GUARD == "compared" and clause_policy.RECOVER
    assert before == (
        policy.limit,
        policy.needed,
        policy.GAPS,
        clause_policy.GUARD,
        clause_policy.RECOVER,
    )


def test_hidden_diagnosis_needs_a_valid_comparison_turn():
    ballots.validate_reason(5, "N", ["I", "24"])
    ballots.validate_reason(5, ["2"], None)
    for vote, code in [
        ("N", None),
        ("U", ["O", "3"]),
        ("N", ["S", "7"]),
        ("N", ["A", "44"]),
        ("N", ["Z", "3"]),
    ]:
        with pytest.raises(ValueError):
            ballots.validate_reason(5, vote, code)
