"""Counterexamples for the frozen selective verifier. These never enter a quality denominator."""

from copy import deepcopy
from random import Random

import pytest

from meeting_agent.studio import selective_review as policy
from meeting_agent.studio.claim_guard import check_result
from scripts.public_eval import selective_report as study


@pytest.mark.parametrize(
    ("source", "draft", "kind"),
    [
        ("华东事业部提供设备，华北事业部负责销售。", "华东事业部负责销售。", "subject"),
        ("甲方销售货车，乙方采购配件。", "甲方采购配件。", "subject"),
        ("公司鼓励员工持股，员工通过平台间接持有股份。", "公司通过平台间接持有股份。", "subject"),
        ("原材料涨价，工期延长。", "原材料涨价导致工期延长。", "cause"),
        ("成本增长导致售价增长。", "售价增长导致成本增长。", "cause"),
        ("新签合同中，直销业务占比为25%。", "直销业务占比为25%。", "scope"),
        ("公司有望今年完成研发工作。", "公司今年完成研发工作。", "scope"),
    ],
)
def test_counterfactual_support(source, draft, kind):
    trace = []
    result = policy.choose(source, draft, trace=trace)
    assert result.action == "withhold" and result.issue == "semantic_" + kind
    assert 0 <= result.span[0] < result.span[1] <= len(source)
    assert result == policy.choose(source, draft, exhaustive=True)
    assert not any(w in str(result.public()) for w in [source, draft])
    assert len(trace) == len(set(trace))


def test_scan_cannot_be_skipped_when_claiming_efficiency():
    traced = []
    source = "市场增长导致利润增长。"
    paraphrase = "利润增长源于市场增长。"
    chosen = policy.choose(source, paraphrase, trace=traced)
    all_checks = []
    assert chosen == policy.choose(source, paraphrase, exhaustive=True, trace=all_checks)
    assert chosen.action != "withhold"
    assert set(traced) < set(all_checks)
    assert "figures" not in traced and "model" not in traced


def test_typographic_and_punctuation_boundaries():
    rng = Random(58)
    parts = [
        "收入",
        "提供",
        "。",
        "增加",
        "，",
        "员工",
        "由于",
        "计划",
        "增长",
        "１",
        "约",
        "产品",
        "公司",
        "通过",
        "业绩",
        "％",
        "💡",
        "\n",
        "客户",
    ]
    for _ in range(150):
        a, b = ("".join(rng.choices(parts, k=rng.randint(3, 18))) for _ in range(2))
        u = policy.choose(a, b)
        assert u == policy.choose(a, b, exhaustive=True)
        if u.span:
            assert 0 <= u.span[0] < u.span[1] <= len(a)


def test_non_ask_keeps_the_existing_scope():
    ordinary = {
        "summary": [{"text": "公司关注价格变化。", "refs": ["a"]}],
        "actions": [],
        "decisions": [],
    }
    check_result("minutes", ordinary, [{"text": "公司持续关注价格变化。", "id": "a"}])
    assert ordinary["summary"]
    assert ordinary["claim_checks"]["attempts"] == 0


def test_public_ledger_detects_an_unpaired_decision():
    sample = study.verify()
    table = deepcopy(study.load(study.TABLE))
    table["rows"][0][study.FIELDS.index("scan")] = 99
    with pytest.raises(ValueError, match="scan"):
        study.decode(
            table,
            sample,
            study.load(study.GRADE),
            study.load(study.TYPES),
            study.load(study.NOTES)["precision_only"],
        )
