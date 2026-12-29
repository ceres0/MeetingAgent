"""Behavioural tests for provenance. No example here counts as a model answer."""

from copy import deepcopy

import pytest

from meeting_agent.studio.claim_guard import check_result
from meeting_agent.studio.exchange_check import choose, nearby
from meeting_agent.studio.exchange_prompt import applies
from meeting_agent.studio.exchange_review import SentenceRequest, review_sentence
from meeting_agent.studio.intelligence import POLICY, QUESTION, ToolRequest, generate, prepare
from meeting_agent.studio.turn_alignment import Alignment, folded, surface
from tests.studio.test_followups import OTHER, PROD, import_meeting


def turns(*rows):
    return [
        {"id": f"t{i}", "speaker": who, "text": text, "part": 0}
        for i, (who, text) in enumerate(rows, 1)
    ]


SOURCE = turns(
    ("唐宁", "试点何时结束？"),
    ("章抒", "📣物流团队已经完成设备配送。"),
    ("唐宁", "客户反馈怎么样？"),
    ("章抒", "客户满意度上升。"),
    ("小梅", "我们负责下一轮验收工作。"),
)


def test_borrowed_voice_is_not_just_a_missing_word():
    line = "唐宁说：「客户满意度上升。」"
    strong = choose(SOURCE, ["t4"], line)
    assert strong.code == "exchange_speaker" and strong.strength == 3
    assert strong.evidence[0]["ref"] == "t4"
    assert not choose(SOURCE, ["t4"], line.replace("唐宁", "章抒"))
    assert not choose(SOURCE, ["t1"], "唐宁说：「试点何时结束？」")


def test_only_the_claim_needs_evidence():
    claim = "章抒提到客户满意度上升。"
    result = choose(SOURCE, ["t2"], claim)
    assert result.code == "exchange_credit"
    assert result.evidence[0]["ref"] == "t4" and result.evidence[0]["cited"] is False
    assert not choose(SOURCE, ["t4"], claim)


def test_distinct_observations_do_not_identify_a_mechanism():
    note = choose(SOURCE, ["t2", "t4"], "设备配送导致客户满意度上升。")
    assert note.code == "exchange_join" and note.strength == 2
    assert [s["ref"] for s in note.evidence] == ["t2", "t4"]
    assert [s["kind"] for s in note.evidence] == ["cause", "effect"]
    a = note.evidence[0]
    assert SOURCE[1]["text"][a["start"] : a["end"]] == "设备配送"
    assert choose(SOURCE, ["t2", "t4"], "设备配送完成，客户满意度上升。") is None
    authorized = turns(("主持", "后续呢？"), ("供应商", "完成设备配送导致客户满意度上升。"))
    assert not choose(authorized, ["t2"], "客户满意度上升源于完成设备配送。")


@pytest.mark.parametrize("claim", ["仓库改造导致材料降价。", "材料降价源于仓库改造。"])
def test_causal_reversal_is_blocked_even_when_all_words_match(claim):
    data = turns(("厂方", "材料降价导致仓库改造。"), ("客户", "请继续。"))
    note = choose(data, ["t1"], claim)
    assert note.kind == "reversal" and note.strength == 3


def test_evidence_does_not_cross_file_or_introduce_unselected_citations():
    data = deepcopy(SOURCE)
    data[-1]["part"] = 1
    window = nearby(data, {v["id"]: i for i, v in enumerate(data)}, ["t4"])
    assert [v["id"] for v in window] == ["t1", "t2", "t3", "t4"]
    ids = ["t2"]
    entry = {"items": [{"refs": ids, "text": "章抒提到客户满意度上升。"}]}
    check_result("ask", entry, data)
    alerts = entry.get("claim_advice") or entry["withheld"]
    assert alerts[0]["refs"] == ids == ["t2"]
    assert alerts[0]["review_evidence"][0]["ref"] == "t4"
    assert "客户满意度" not in str(alerts)


def test_stale_pointer_is_not_reused_for_next_statement():
    obj = {
        "items": [
            {"refs": ["t2", "t4"], "text": "设备配送导致客户满意度上升。"},
            {"refs": ["t4"], "text": "客户满意度上升。"},
        ]
    }
    check_result("ask", obj, SOURCE, strict_evidence=True)
    assert len(obj["items"]) == 1
    assert obj["items"][0]["text"] == "客户满意度上升。"
    assert obj["withheld"][0]["issue"] == "exchange_join"
    assert not obj.get("claim_advice")


def test_lexical_coverage_respects_offsets_and_word_order():
    s = surface("👋 計畫 ＡＢＣ。交付")
    assert s.text == "计划abc交付"
    assert s.span(2, 5) == (5, 8)
    index = Alignment(SOURCE, ["t1", "t2"])
    match = index.rank("已经完成设备配送。").top(index.cited)
    assert match.turn == 1 and match.longest >= 6
    assert "设备配送" in SOURCE[match.turn]["text"][match.start : match.end]


def test_other_inputs_stop_without_scanning_large_windows():
    assert not choose(SOURCE * 11, ["t1"], "甲负责。")
    assert not choose(SOURCE, ["absent"], "确认。")
    assert not choose(SOURCE, ["t2"], "交付" * 401)
    assert not choose(SOURCE[:1], ["t1"], "请确认。")
    assert not applies("这几轮融资有什么变化？", 4)
    assert not applies("请结合前后发言，说明条件。", 1)
    assert applies("请结合前后发言，说明条件。", 4)
    assert folded("負責與開發") == "负责与开发"


def packet():
    return {
        "turns": SOURCE,
        "title": "核对",
        "meeting_id": "demo",
        "revision": 0,
        "content_revision": 0,
        "source_revision": "0" * 64,
        "meeting_date": None,
        "meeting_timezone": None,
    }


def test_review_returns_only_reason_and_locations():
    doc = packet()
    payload = SentenceRequest(
        text="设备配送导致客户满意度上升。",
        strict_evidence=True,
        refs=["t4", "t2"],
        source_revision="0" * 64,
        base_revision=0,
    )
    x = review_sentence(doc, payload)
    assert x["read_only"] and x["requests"] == 0
    assert x["refs"] == ["t2", "t4"] and len(x["review_evidence"]) == 2
    assert x["issue"] == "exchange_join" and payload.text not in str(x)
    assert (
        review_sentence(doc, payload.model_copy(update={"text": "客户满意度上升至48%。"}))["issue"]
        == "unverified_number"
    )


def test_review_endpoint_requires_current_revision_and_same_workspace(client):
    project = client.post(PROD + "/projects", json={"name": "句子核验"}).json()["project_id"]
    text = "\n".join(t["speaker"] + "：" + t["text"] for t in SOURCE)
    base = import_meeting(client, project, text, "2026-07-08", "校对")
    before = client.get(base).json()
    req = {
        "source_revision": before["source_revision"],
        "base_revision": 0,
        "text": "设备配送导致客户满意度上升。",
        "refs": ["t2", "t4"],
        "strict_evidence": True,
    }
    url = base + "/review-sentence"
    result = client.post(url, json=req)
    assert result.status_code == 200
    assert result.json()["issue"] == "exchange_join"
    assert req["text"] not in result.text
    assert client.post(url, json=req, headers=OTHER).status_code == 404
    assert client.post(url, json=req | {"base_revision": 1}).status_code == 409
    for invalid in (
        {"refs": []},
        {"refs": ["t2", "t2"]},
        {"refs": ["t999"]},
        {"refs": ["t1"] * 6},
        {"text": " "},
        {"text": "中文" * 401},
        {"strict_evidence": "false"},
        {"allow_cloud": True},
    ):
        resp = client.post(url, json=req | invalid)
        assert resp.status_code == 422
        assert req["text"] not in resp.text
    after = client.get(base).json()
    assert before["turns"] == after["turns"] and before["revision"] == after["revision"]


def test_multi_turn_review_keeps_original_prompt_disclosure_and_call_budget():
    class Fake:
        provider = "replay"
        endpoint = "local"
        models = ["recorded"]
        available = True

        def __init__(self):
            self.calls = []

        def complete(self, model, system, payload, limit):
            assert system == POLICY + QUESTION
            self.calls.append(payload)
            return {"items": [{"refs": ["t2", "t4"], "text": "设备配送导致客户满意度上升。"}]}, 10

    doc = packet()
    req = ToolRequest(
        tool="ask",
        model="recorded",
        base_revision=0,
        source_revision="0" * 64,
        question="请结合前后发言，说明事项之间的关系。",
        strict_evidence=True,
        mask_sensitive=False,
    )
    gateway = Fake()
    plan = prepare(doc, req, gateway, "demo")
    assert not gateway.calls
    result = generate(gateway, doc, req, plan, lambda _: None)
    assert result["requests"] == len(gateway.calls) == 1
    assert gateway.calls[0]["turns"] == plan.preview["disclosure"]["turns"]
    assert result["withheld"][0]["issue"] == "exchange_join"
    assert not result["items"] and result["claim_checks"]["attempts"] == 0


def test_first_person_resolution_requires_full_identity_and_same_predicate():
    doc = packet()
    doc["turns"] = turns(("唐宁", "我负责复核付款条件。"), ("章抒", "稍后再确认。"))
    req = SentenceRequest(
        text="唐宁负责复核付款条件。",
        refs=["t1"],
        source_revision=doc["source_revision"],
        base_revision=0,
    )
    assert review_sentence(doc, req)["state"] == "unconfirmed"
    changed = req.model_copy(update={"text": "章抒负责复核付款条件。"})
    assert review_sentence(doc, changed)["state"] == "check"


def test_bounded_chinese_normalization_is_not_blanket_simplification():
    assert folded("客戶的計畫與帳戶") == "客户的计划与账户"
    assert surface("计。画廊").text == "计画廊"
    assert surface("畫廊").text == "画廊"


def test_plausible_roles_do_not_override_an_explicit_correction():
    doc = packet()
    doc["turns"] = turns(("唐宁", "我负责复核付款条件。"), ("章抒", "更正，章抒负责复核付款条件。"))
    req = SentenceRequest(
        text="唐宁负责复核付款条件。",
        refs=["t1"],
        source_revision=doc["source_revision"],
        base_revision=0,
    )
    out = review_sentence(doc, req)
    assert out["state"] == "check" and out["issue"] == "revision" and out["later_ref"] == "t2"
