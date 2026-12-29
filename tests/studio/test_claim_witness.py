"""Disclosure and counterfactual tests for purpose and ownership checks."""

import json
from copy import deepcopy
from unittest.mock import patch

import pytest

from meeting_agent.studio import claim_guard
from meeting_agent.studio import claim_witness as policy
from scripts.public_eval import witness_wire
from tests.studio.test_exchange_check import turns


def source(a, b, q="最近做了哪些事？", r="另一个团队有何进展？"):
    return turns(("提问方", q), ("答复方", a), ("提问方", r), ("答复方", b))


def evaluate(rows, claim, refs=("t2", "t4"), *, full=True, strict=False, balanced=False):
    body = {"items": [{"text": claim, "refs": list(refs)}]}
    before = deepcopy(rows)
    with patch.multiple(claim_guard, RECHECK_SUPPORT=True, REQUIRE_WITNESS=full):
        claim_guard.check_result(
            "ask", body, rows, strict_evidence=strict, balanced_evidence=balanced
        )
    assert before == rows
    assert body["claim_checks"]["attempts"] == 0
    for key in ("withheld", "claim_advice"):
        for note in body.get(key, []):
            assert claim not in str(note)
            for v in note.get("review_evidence", []):
                turn = next(t for t in rows if t["id"] == v["ref"])
                assert 0 <= v["start"] < v["end"] <= len(turn["text"])
                assert (v["ref"] in refs) == v["cited"]
    return body


FIRST = "生产部门完成质量审核"
SECOND = "服务台集中采购打印机"


@pytest.mark.parametrize("op", ["旨在促成", "意在", "用以", "为此", "从而"])
def test_different_question_pairs_support_actions_but_not_the_inserted_link(op):
    rows = source("今年" + FIRST + "，避免延期交付。", SECOND + "。")
    unrelated = FIRST + "，" + op + SECOND + "。"
    assert evaluate(rows, FIRST + "。" + SECOND + "。")["items"]
    assert evaluate(rows, FIRST + "，旨在避免延期交付。")["items"]
    held = evaluate(rows, unrelated)["withheld"][0]
    assert held["issue"] == "exchange_join"
    assert {v["ref"] for v in held["review_evidence"]} == {"t2", "t4"}
    assert evaluate(rows, unrelated, strict=True)["withheld"]


def test_actual_followup_licenses_a_bridge_and_references_do_not_change():
    text = "公司完成资料验收，旨在促成南区完成屋顶防水工程。"
    rows = source(
        "公司完成资料验收。", "南区完成屋顶防水工程。", r="完成资料验收是为了南区的屋顶防水工程吗？"
    )
    # The question links the topics. It does not by itself confirm the intent.
    w = policy.Witness(rows, ["t2", "t4"], text)
    assert not list(w.relations())
    rows[-1]["text"] = "是的，公司完成资料验收就是为了南区的屋顶防水工程。"
    assert evaluate(rows, text, ["t2", "t3", "t4"])["items"][0]["refs"] == ["t2", "t3", "t4"]


def test_question_goal_does_not_become_the_reply_or_an_automatic_citation():
    rows = source(
        "近期公司启动产品提价方案。", "逐步扩大人员规模。", "是否会通过产品提价降低财务杠杆？"
    )
    text = "公司启动产品提价方案，旨在降低财务杠杆。"
    case = evaluate(rows, text)
    note = case["withheld"][0]
    assert note["refs"] == ["t2", "t4"]
    assert "问题" in note["route"]["detail"]
    assert [(v["ref"], v["cited"]) for v in note["review_evidence"]] == [
        ("t2", True),
        ("t1", False),
    ]
    assert evaluate(rows, text, full=False)["items"]
    assert evaluate(rows, text, balanced=True)["items"]
    rows[1]["text"] = "是的，公司启动产品提价方案。"
    assert evaluate(rows, text, ["t1", "t2"])["items"]
    rows[1]["text"] = "公司启动产品提价方案，目标是降低财务杠杆。"
    assert evaluate(rows, text)["items"]


def test_declared_goal_or_unsupported_extension():
    statement = "公司正在建设仓储中心"
    rows = source(statement + "。", "市场部正在更新销售价格。")
    claim = statement + "，旨在消除华东地区客户流失。"
    assert evaluate(rows, claim)["withheld"]
    assert evaluate(rows, statement + "。")["items"]
    assert evaluate(rows, statement + "，但未说明是否为了消除华东地区客户流失。")["items"]
    rows[1]["text"] = statement + "，目标是消除华东地区客户流失。"
    assert evaluate(rows, claim)["items"]


def test_independent_topics_may_be_in_a_single_answer():
    left, right = "市区建成社区体验中心", "南区完成屋顶防水工程"
    rows = source(left + "。此外，" + right + "。", "按期上报。")
    text = left + "，旨在促成" + right + "。"
    note = evaluate(rows, text)["withheld"][0]
    assert "同一段" in note["route"]["detail"]
    assert {p["ref"] for p in note["review_evidence"]} == {"t2"}
    assert evaluate(rows, left + "。" + right + "。")["items"]


def test_answer_only_grounding_requires_the_same_activity_and_status():
    rows = source("公司目前不满足出口许可条件。", "目前服务台集中采购打印机。")
    refs = ["t2", "t4"]

    def certificate(text):
        finding = (
            "exchange_join",
            {"review_evidence": [{"kind": "anchor", "cited": True}], "route": {"detail": "片段"}},
        )
        return policy.Witness(rows, refs, text).certified(finding)

    assert certificate("公司目前不满足出口许可条件，因此不能申请出口许可。")
    for text in (
        "公司不满足出口许可条件，因此不能进口零件。",
        "公司不满足出口许可条件，因此一直无法申请出口许可。",
        "公司不满足出口许可条件，因此获得出口许可。",
        "公司不满足出口许可条件，因此客户无法申请出口许可。",
    ):
        assert not certificate(text)
    rows[1]["text"] = "如果订单未通过，公司可能不满足出口许可条件。"
    assert not certificate("公司不满足出口许可条件，因此不能申请出口许可。")


def test_retrieved_question_is_never_used_to_reinstate_an_unconfirmed_change():
    rows = source(
        "公司正在建设仓储中心。", "市场部正在更新销售价格。", "公司已经建设仓储中心了吗？"
    )
    cells = [
        "公司正在建设仓储中心，市场部正在更新销售价格。",
        "公司已经建设仓储中心，市场部正在更新销售价格。",
        "公司正在建设仓储中心，旨在更新销售价格。",
    ]
    original = (
        "exchange_position",
        {
            "review_evidence": [{"ref": "t1", "cited": False}],
            "route": {"action": "withhold", "detail": "问题"},
        },
    )
    changes = [policy.review(rows, ["t2", "t4"], v, original, enforce=False) for v in cells]
    assert changes[0][1]["route"]["action"] == "remind"
    assert all(v["cited"] for v in changes[0][1]["review_evidence"])
    assert changes[1:] == [original, original]
    assert (
        policy.review(rows, ["t2", "t4"], cells[0], original, enforce=True, strict=True) == original
    )


@pytest.mark.parametrize("mask", ["dup", "missing", "parts", "long", "budget", "size", "short"])
def test_invalid_or_out_of_domain_windows_leave_the_last_decision_alone(mask):
    rows = source(FIRST + "。", SECOND + "。")
    refs = ["t2", "t4"]
    if mask == "dup":
        refs.append("t4")
    if mask == "missing":
        refs[0] = "t99"
    if mask == "parts":
        rows[1]["part"] = 2
    if mask == "long":
        rows[1]["text"] = "嗯" * 1001
    if mask == "short":
        rows = rows[:3]
    if mask == "size":
        rows += rows * 6
    if mask == "budget":
        rows += [dict(id=str(i), text="嗯" * 960, speaker="其他") for i in range(8)]
    prior = ("test", {"route": {"action": "remind"}})
    assert (
        policy.review(rows, refs, FIRST + "，旨在促成" + SECOND + "。", prior, enforce=True)
        is prior
    )


def test_blinding_keeps_order_and_counts_duplicates_and_invalid_requests():
    turns_ = [["发言人甲", "已安排。"], ["发言人乙", "谢谢。"]] * 2
    inputs = [["a", turns_], ["b", turns_]]

    def row(key, size, items, state):
        return dict(id=key + "-" + size + "-prior", status=state, raw=json.dumps({"items": items}))

    item = {"text": "已安排。", "refs": ["t1", "t2"]}
    pack = dict(
        rows=[
            row("a", "large", [item, dict(item, refs=["t2", "t1"])], "multiple"),
            row("a", "small", [], "empty"),
            row("b", "small", [item], "ok"),
            row("b", "large", None, "format"),
        ]
    )
    cards, slots = witness_wire.statements(pack, inputs)
    assert len(cards) == 2
    assert slots[0][1][0] == slots[0][1][1] != slots[2][1][0]
    assert slots[1][1] == slots[3][1] == []
    pack["rows"][1]["id"] = pack["rows"][0]["id"]
    with pytest.raises(ValueError):
        witness_wire.statements(pack, inputs)
