"""All sentences and identities here are invented. Test the real service and the local comparisons."""

import copy
import json
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    claim_guard,
    clause_policy,
    edge_proof,
    owner_proof,
)
from meeting_agent.studio import (
    ownership_review as router,
)
from meeting_agent.studio.gateway import AgentError
from tests.studio.test_clause_policy import BAD, call


def sample13():
    return [
        dict(id="t1", speaker="发言人A", text="请介绍一下当前的仓储安排和售后问题。"),
        dict(
            id="t2",
            speaker="发言人B",
            text="青山技术集团在北方增加了售后网点。青山物流集团今年负责仓储，管理720万元物资。",
        ),
        dict(id="t3", speaker="发言人A", text="中心打算怎样帮门店缩短等待时间？"),
        dict(
            id="t4",
            speaker="发言人C",
            text="彩桥服务中心推出备用设备计划。我们将在下周公布新的客户回访计划。",
        ),
    ]


def graph(q, r, t=None):
    t = sample13() if t is None else t
    return router.additional(t, r, q, False)


def reply13(q, r, t=None, mode="attributed", **kwargs):
    t = sample13() if t is None else t
    result = dict(items=[dict(text=q, refs=r)])
    with patch.object(clause_policy, "GUARD", mode):
        claim_guard.check_result("ask", result, t, **kwargs)
    return result


@pytest.mark.parametrize("mode", ("attributed", "deliberate", "limited"))
def test_same_amount_cannot_move_to_a_similarly_named_company(mode):
    turns = sample13()
    snapshot = copy.deepcopy(turns)
    old = "青山技术集团管理720万元物资。"
    good = "青山物流集团管理720万元物资。"
    assert reply13(old, ["t2"], mode="off")["items"]
    report = reply13(old, ["t2"], turns, mode)["withheld"][0]
    assert report["issue"] == "exchange_speaker"
    assert [v["ref"] for v in report["review_evidence"]] == ["t2", "t2"]
    segments = [turns[1]["text"][r["start"] : r["end"]] for r in report["review_evidence"]]
    assert "青山技术集团" in segments[0] and "青山物流集团" in segments[1] and "720" in segments[1]
    assert reply13(good, ["t2"], turns, mode)["items"] and turns == snapshot


def test_group_total_peer_examples_and_uncited_text_do_not_create_a_new_number_check():
    rows = sample13()
    for claim in (
        "青山技术集团合计管理720万元物资。",
        "青山技术集团的子公司管理720万元物资。",
        "青山技术集团、青山物流集团共同管理720万元物资。",
        "青山技术集团管理720万元物资吗？",
    ):
        assert not owner_proof.numbers(rows, ["t2"], claim)
    assert not graph("青山技术集团管理720万元物资。", ["t1", "t3"])
    rows[1]["text"] += "青山技术集团另管理720万元物资。"
    assert not owner_proof.numbers(rows, ["t2"], "青山技术集团管理720万元物资。")


def test_competing_speaker_but_not_new_explicit_subject():
    refs = ["t2", "t4"]
    wrong = "青山技术集团推出备用设备计划，将在下周公布新的客户回访计划。"
    assert reply13(wrong, refs)["withheld"][0]["issue"] == "exchange_speaker"
    separate = "青山技术集团在北方增加了售后网点，彩桥服务中心推出备用设备计划。"
    assert not graph(separate, refs)
    assert reply13(separate, refs)["items"]
    assert not graph("两家公司合作推出备用设备计划。", refs)
    t = sample13()
    t[3]["text"] = "青山方面向我们提供了授权。" + t[3]["text"]
    # The text still explicitly names the service centre as the operator.
    assert owner_proof.substitution(t, refs, wrong)
    for preface in ("我们青山", "青山方面"):
        t[3]["text"] = preface + "推出备用设备计划。我们将在下周公布新的客户回访计划。"
        assert not owner_proof.substitution(t, refs, wrong)
        assert reply13(wrong, refs, t)["items"]


@pytest.mark.parametrize(
    "connector", ["为了让", "以便", "因而", "从而推动", "旨在促成", "由此导致"]
)
def test_detect_a_new_relation_between_two_intact_quotations(connector):
    t = sample13()
    refs = ["t2", "t4"]
    a = "青山技术集团在北方增加了售后网点"
    b = "彩桥服务中心推出备用设备计划"
    sentence = a + "，" + connector + b + "。"
    if connector != "由此导致":
        marks = edge_proof.minimal_pair(t, refs, sentence)
        assert [m["ref"] for m in marks] == refs
        assert reply13(sentence, refs, t)["withheld"][0]["issue"] == "exchange_join"
    else:
        assert graph(sentence, refs) or reply13(sentence, refs, t).get("withheld")
    assert graph(a + "。" + b + "。", refs) is None
    t[1]["text"] += sentence
    assert not graph(sentence, refs, t)


def test_implicit_change_and_supported_causal_clause_are_distinct():
    t = sample13()
    t[1]["text"] = (
        "我们通过统一派车改善了供应链调度。周末的运力安排仍在讨论。另一项进展是新办卡用户的复购率接近一半。"
    )
    claim = "统一派车改善供应链调度，推动新用户复购率提升。"
    assert reply13(claim, ["t2"], t, mode="off")["items"]
    assert reply13(claim, ["t2"], t)["withheld"][0]["issue"] == "exchange_join"
    marks = edge_proof.association(t, ["t2"], claim)
    assert len(marks) == 2 and all(m["ref"] == "t2" and m["cited"] for m in marks)
    assert marks[0]["end"] < marks[1]["start"]
    t[1]["text"] += "统一派车改善了供应链调度，推动新用户复购率提升。"
    assert not graph(claim, ["t2"], t)


def test_step_size_depends_on_type_and_density_not_speaker_identity():
    f = dict(x_mean_outside=0.04)
    assert router.cut("attributed", "outside", "发言人D指出方案目标。", ["t4"], f) == 2.5
    assert router.cut("attributed", "outside", "发言人A指出方案目标。", ["t2"], f) == 2.5
    assert (
        router.cut(
            "attributed", "outside", "发言人D指出方案目标。", ["t4"], dict(x_mean_outside=0.43)
        )
        == 1.25
    )
    assert (
        router.cut(
            "attributed",
            "voice",
            "发言人A介绍产品。",
            ["t3"],
            dict(x_lost_speaker=0.5, p_speaker=0.3),
        )
        == 0.85
    )
    assert router.cut("deliberate", "premise", "某件事。", ["t2", "t4"], {}) == 1.25


def test_a_disjoint_single_speaker_survives_a_siblings_bad_quantity_with_receipt():
    t = sample13()
    t[1]["text"] = "门店采用新的排班制度，周末开放维修预约。"
    text = "发言人B指出门店采用新的排班制度，周末开放维修预约。"
    with patch.object(clause_policy, "GUARD", "attributed"):
        result = call([(BAD, ["t4"]), (text, ["t2"])], sources=t)
        assert result["items"] == [{"text": text, "refs": ["t2"]}]
        assert result["partial_validation"] == dict(original=2, visible=1, numeric=1)
        assert "75473" not in json.dumps(result)
        assert result["withheld"][0]["original_position"] == 1
        for alt, r in (
            (text, ["t4"]),
            (text.replace("B", "D"), ["t2"]),
            (text.replace("B", "B和发言人C"), ["t2"]),
            (text.replace("指出", "同意"), ["t2"]),
            ("发言人B表示上述数据准确。", ["t2"]),
        ):
            with pytest.raises(AgentError):
                call([(alt, r), (BAD, ["t4"])], sources=t)
        with pytest.raises(AgentError):
            call([(text, ["t2"]), (BAD, ["t2"])], sources=t)
        for option in (dict(strict=True), dict(balanced=True)):
            with pytest.raises(AgentError):
                call([(text, ["t2"]), (BAD, ["t4"])], sources=t, **option)


def test_cannot_release_when_optional_judge_or_input_file_boundaries_apply():
    t = sample13()
    t[1]["text"] = "北区网点增加，能提供维修咨询服务。"
    x = "发言人B表示北区网点增加，能提供维修咨询服务。"

    class Never:
        def score(self, *args):
            raise AssertionError("no extra calls")

    with patch.object(clause_policy, "GUARD", "attributed"):
        with pytest.raises(AgentError):
            call([(x, ["t2"]), (BAD, ["t4"])], sources=t, model=Never())
        t[3]["part"] = 3
        with pytest.raises(AgentError):
            call([(x, ["t2"]), (BAD, ["t4"])], sources=t)
