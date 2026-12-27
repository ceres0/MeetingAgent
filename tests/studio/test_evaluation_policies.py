"""Control selection and cost bookkeeping with synthetic inputs only."""

import pytest

from scripts.public_eval.council_sample import parts
from scripts.public_eval.rewrite_route import choose, common
from scripts.public_eval.support_calibrate import select


@pytest.mark.parametrize(
    "policy,first,second,expected,calls",
    [
        ("small", (True, 0.78), (True, 0.8), "small", ["small"]),
        ("large", (True, 0.78), (False, 0.9), None, ["large"]),
        ("fallback", (True, 0.7), (True, 0.9), "small", ["small"]),
        ("fixed", (True, 0.7), (True, 0.9), "small", ["small", "large"]),
        ("ranked", (True, 0.7), (True, 0.9), "large", ["small", "large"]),
        ("adaptive", (True, 0.85), (True, 0.99), "small", ["small"]),
        ("adaptive", (True, 0.8), (True, 0.9), "large", ["small", "large"]),
        ("adaptive", (True, 0.8), (True, 0.8), "small", ["small", "large"]),
        ("adaptive", (True, 0.8), (False, 0.9), "small", ["small", "large"]),
        ("adaptive", (False, 0.95), (False, 0.99), None, ["small", "large"]),
        ("adaptive", (False, 0.95), (True, 0.75), "large", ["small", "large"]),
    ],
)
def test_only_requested_candidates_can_be_selected(policy, first, second, expected, calls):
    log = []

    def request(name):
        log.append(name)
        return {"small": first, "large": second}[name]

    assert choose(policy, request) == expected
    assert log == calls


def test_retained_subsequence_cannot_validate_meaning():
    assert common("现场无法通过审核。", "现场通过审核。") == 1
    assert common("甲乙丙", "丙乙甲") == pytest.approx(1 / 3)
    assert common("A ３，b", "a3B") == 1
    assert common("中文。", "。") == 0


def test_cuts_respect_error_budget_and_tie_break():
    def row(size, cut, a, r, u):
        return {
            "size": size,
            "cut": cut,
            "pilot": {"A": a, "R": r, "U": u},
            "transfer": {"A": 0, "R": 0, "U": 0},
        }

    no_gain = [row("small", 0.5, 3, 10, 1), row("base", 0.2, 0, 10, 7), row("base", 0.1, 2, 2, 0)]
    assert select(no_gain)["diagnosis_only"]
    items = [
        *no_gain,
        row("small", 0.5, 1, 5, 0),
        row("base", 0.1, 0, 4, 1),
        row("small", 0.1, 0, 4, 1),
        row("small", 0.05, 0, 4, 1),
    ]
    assert select(items) == {"size": "small", "cut": 0.05, "diagnosis_only": False}


def test_column_extraction_does_not_trust_the_first_fragment_or_stitch_pages():
    sentence = "这里的试验目前还没有结束，初期将主要考虑流程有没有疏漏，等到大家审核完成后才考虑开放更多测试名额。"
    assert list(parts(sentence)) == []
    assert list(parts("上一栏的末尾。" + sentence + "后半句")) == [sentence]
    assert list(parts("上一栏的末尾。" + sentence[:-1])) == []
