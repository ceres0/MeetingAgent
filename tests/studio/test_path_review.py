"""These invented examples exercise edge direction, scope and evidence ownership."""

from copy import deepcopy

import pytest

from meeting_agent.studio import exchange_check
from meeting_agent.studio.claim_guard import check_result
from meeting_agent.studio.path_review import assess, decide
from meeting_agent.studio.path_weights import COEFFICIENTS
from tests.studio.test_exchange_check import turns

CASES = turns(
    ("甲部", "研发经费的增长率低于市场费用增长率。"),
    ("乙组", "目前仍有余力。"),
    ("甲部", "大家是否需要引入第三方的调试服务，例如非驻场联调？"),
    ("乙组", "我们将通过现有工具快速交付。"),
    ("甲部", "技术人员非常稳定，公司实施了股权激励。"),
    ("乙组", "上海门店开了一个新柜台。"),
)


def review(data, refs, text, strict=False):
    names = ["t" + k for k in refs]
    answer = {"items": [{"refs": names, "text": text}]}
    check_result("ask", answer, data, strict_evidence=strict)
    assert answer["claim_checks"]["attempts"] == 0
    note = (answer.get("withheld") or answer.get("claim_advice") or [None])[0]
    if note:
        assert note["refs"] == names and text not in str(note)
        for loc in note.get("review_evidence", []):
            content = next(t["text"] for t in data if t["id"] == loc["ref"])
            assert 0 <= loc["start"] < loc["end"] <= len(content)
            assert loc["cited"] == (loc["ref"] in names)
    return note["issue"] if answer.get("withheld") else "notice" if note else "clear"


@pytest.mark.parametrize(
    ("refs", "claim", "flag"),
    [
        ("1", "公司研发经费的增长率下降。", "measure_comparison"),
        ("1", "研发经费的增长率低于市场费用增长率。", "clear"),
        ("34", "公司将通过非驻场联调快速交付。", "exchange_position"),
        ("3", CASES[2]["text"], "clear"),
        ("5", "技术人员非常稳定，实施了股权激励。", "clear"),
        ("5", "技术人员稳定得益于股权激励。", "exchange_join"),
        ("6", "乙组称上海门店开了一个新柜台，甲部认可。", "exchange_position"),
    ],
)
def test_provenance_is_a_precondition_for_a_veto(refs, claim, flag):
    assert review(CASES, refs, claim) == flag
    ids = ["t" + n for n in refs]
    for strict in (True, False):
        fast, full = [], []
        a = decide(CASES, ids, claim, strict=strict, trace=fast)
        b = decide(CASES, ids, claim, strict=strict, trace=full, exhaustive=True)
        assert a == b and set(fast) <= set(full)
        if strict and flag not in ("notice", "clear"):
            assert review(CASES, refs, claim, True) not in ("notice", "clear")


def test_a_hedged_hypothesis_is_visible_with_its_sources():
    text = "试产期间技工人数上升，可能使得采购成本保持稳定。"
    q = turns(("甲组", "试产期间技工人数上升。"), ("乙组", "采购成本保持稳定。"))
    assert review(q, "12", text) == "notice"
    assert review(q, "12", text, True) == "exchange_join"
    assert review(q, "12", text.replace("可能使得", "因此")) == "exchange_join"
    assert review(q, "12", text.replace("可能使得", "")) == "clear"


def test_a_reply_can_supply_a_cause_in_either_direction():
    a = turns(("甲组", "我们刚完成了渠道优化。"), ("乙组", "因此获客成本有所下降。"))
    b = turns(("甲组", "获客成本有所下降。"), ("乙组", "这是因为我们刚完成了渠道优化。"))
    assert review(a, "12", "获客成本下降是因为渠道优化。") == "clear"
    assert review(b, "12", "渠道优化导致获客成本下降。") not in (
        "exchange_join",
        "exchange_position",
    )


def test_speaker_mask_outside_radius_does_not_require_expanding_the_window():
    data = turns(
        ("发言人A", "继续下一项。"),
        *[(f"发言人{c}", "我们看看资料。") for c in "BCDE"],
        ("发言人F", "📦 采购需求仍在复核。"),
    )
    positions = {r["id"]: i for i, r in enumerate(data)}
    neighborhood = exchange_check.nearby(data, positions, ["t6"])
    assert len(neighborhood) == 5
    for speaker, want in (("A", "exchange_speaker"), ("F", "clear")):
        assert review(data, "6", "发言人" + speaker + "说：「📦 采购需求仍在复核。」") == want


def test_paths_do_not_consume_evidence_from_another_file_or_an_unknown_speaker():
    data = deepcopy(CASES)
    data[5]["part"] = 2
    assert (
        assess(
            data, {r["id"]: i for i, r in enumerate(data)}, ["t5", "t6"], "甲部强烈支持乙组的建议。"
        )
        is None
    )
    data[0]["speaker"] = None
    assert not decide(data, ["t1"], "发言人A说：「研发经费的增长率低于市场费用增长率。」")
    for refs, sentence in (
        (["none"], "有效吗？"),
        (["t5", "t5"], "承诺。"),
        (["t4"], "演示" * 410),
    ):
        assert decide(data, refs, sentence) is None
    assert all(key.isascii() and isinstance(v, float) for key, v in COEFFICIENTS.items())
