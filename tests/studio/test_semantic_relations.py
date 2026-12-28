"""Counterfactuals are for behavioral checks, never blind quality estimates."""

import pytest

from meeting_agent.studio import semantic_policy as policy
from meeting_agent.studio.claim_guard import ClaimGuard
from meeting_agent.studio.relation_safety import checked
from meeting_agent.studio.support_graph import align, view
from scripts.public_eval.semantic_report import best, gate, verify_version


@pytest.mark.parametrize(
    ("s", "t", "category"),
    [
        ("财务部负责设计，采购部负责施工。", "财务部负责施工。", "subject"),
        ("甲厂向乙厂提供原材料，物流组负责配送。", "乙厂向甲厂提供原材料。", "subject"),
        ("原料涨价导致项目延期。", "项目延期造成原料涨价。", "cause"),
        ("东区订单减少，试点进度延期。", "东区订单减少导致试点进度延期。", "cause"),
        ("华北区新增合同占比为２７％。", "华北区合同占比为27%。", "scope"),
    ],
)
def test_support_requires_the_relationship(s, t, category):
    result = checked(s, t)
    assert result.action == "withhold"
    assert result.issue == "semantic_" + category
    assert result.check == "semantic" and result.public()["route"]["detail"]
    lo, hi = result.span
    assert 0 <= lo < hi <= len(s)
    assert t not in str(result.public())
    guard = ClaimGuard()
    assert guard.review(t, [s], draft_answer=True, strict_evidence=True)
    assert guard.calls == 0


@pytest.mark.parametrize(
    ("source", "text"),
    [
        ("原料涨价导致项目延期。", "项目延期源于原料涨价。"),
        ("财务部负责设计，采购部负责施工。", "采购部负责施工。"),
        ("市场份额保持稳定，公司为消费者提供产品。", "公司提供产品。"),
        ("公司向客户提供售后服务。", "公司给客户提供售后服务。"),
        ("西区客户新增订单占比为４５％。", "西区客户新增订单占比45%。"),
    ],
)
def test_no_penalty_for_supported_changes(source, text):
    assert checked(source, text).action != "withhold"


@pytest.mark.parametrize(
    ("s", "t", "expected"),
    [
        ("2024年完成合同交付。新签订单占比50%。", "新签订单占比50%。", "pass"),
        ("市场降温导致销量下滑。销量下滑导致市场降温。", "销量下滑导致市场降温。", "pass"),
        ("市场增长导致利润增长。", "利润增长导致市场增长。", "withhold"),
        ("甲方销售货车，乙方采购配件。", "甲方采购配件。", "withhold"),
    ],
)
def test_audited_boundaries(s, t, expected):
    for strict in [False, True]:
        assert policy.choose(s, t, strict=strict).action != expected
        assert checked(s, t, strict=strict).action == expected


def test_original_offsets_and_clause_reordering():
    a, b = view("📎 年报。销售部负责签约。"), view("销售部负责签约，年报。")
    pos = align(b, a)
    assert a.where[pos[0]] == 5
    assert pos[-1] < pos[0]
    s = "📎 通知。工程部负责生产，销售部负责签约。"
    c = checked(s, "工程部负责签约。")
    i, j = c.span
    assert s[i:j] == "销售部负责签约"


def test_identical_scan_without_unnecessary_scores(monkeypatch):
    trace = []

    def fake(*args):
        trace.append(1)
        return -10.0

    monkeypatch.setattr(policy, "margin", fake)
    s, t = "公司持续关注市场。", "公司关注市场。"
    a = policy.choose(s, t)
    assert not trace
    assert a == policy.choose(s, t, exhaustive=True)
    assert len(trace) == 1
    assert policy.choose(s, s).action == "pass"
    assert policy.choose(s * 120, t) == policy.previous(s * 120, t)
    assert len(trace) == 1


def test_later_contradiction_does_not_reuse_an_advisory_span():
    guard = ClaimGuard()
    guard.review(
        "项目延期造成原料涨价。",
        ["原料涨价导致项目延期。"],
        draft_answer=True,
        strict_evidence=True,
    )
    assert guard.focus
    assert not guard.route_fields("revision")
    guard.review("继续跟进。", ["继续跟进。"], draft_answer=True)
    assert guard.focus is None


def test_candidates_and_thresholds_are_pinned():
    verify_version()


def test_budget_is_in_percentage_points_and_ties_are_real():
    a = {"A": 49, "miss": 12, "false": 3, "cost": [15], "usable": 28, "n": 80}
    b = a | {"false": 4, "miss": 9, "cost": [13]}
    assert not gate(a, b)["within_budget"]
    assert all(gate(a | {"A": 50}, b).values())
    assert best({"before": a, "old_strict": b, "fixed": a, "scan": a, "strict": b}) == "fixed"
