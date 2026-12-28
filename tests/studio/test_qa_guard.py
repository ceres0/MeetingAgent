"""Factual checks and bounded evidence packing in long model calls, entirely offline."""

import pytest
from pydantic import ValidationError

from meeting_agent.studio.actions import Selection
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from scripts.public_eval.live_compare import Excerpt, doc_for


class Fake:
    provider = "Mock"
    endpoint = "local"
    available = True
    models = ["test"]

    def __init__(self, answer=None):
        self.answer = answer
        self.calls = 0

    def complete(self, *_args):
        self.calls += 1
        return self.answer, 1


def ask(doc, gw, q="最终确认的交付时间是什么？"):
    req = ToolRequest(
        question=q,
        tool="ask",
        model="test",
        base_revision=0,
        source_revision=doc["source_revision"],
    )
    return req, prepare(doc, req, gw, "independent")


def fixture_doc():
    return doc_for(
        Excerpt(
            case="safe",
            question="发布方案",
            passages=["3月15日演练，提升 １２.５ ％，耗费1,020万元。", "6月10日交付，下周一确认。"],
        )
    )


@pytest.mark.parametrize(
    "text,refs,reason",
    [
        ("交付定在6月10日", ["t1"], "unverified_number"),
        ("3月10日交付", ["t1", "t2"], "unverified_date"),
        ("耗费1020亿元", ["t1"], "unverified_number"),
        ("提升12.5", ["t1"], "unverified_number"),
        ("明天确认", ["t2"], "unverified_date"),
        ("周三确认", ["t2"], "unverified_date"),
        ("据t2所说", ["t1"], "invalid_citation"),
        ("增长-12.5%", ["t1"], "unverified_number"),
    ],
)
def test_rejects_even_one_unsupported_statement_without_retry(text, refs, reason):
    doc = fixture_doc()
    gw = Fake(
        {"items": [{"text": "演练在3月15日举行", "refs": ["t1"]}, {"text": text, "refs": refs}]}
    )
    req, plan = ask(doc, gw)
    with pytest.raises(AgentError, match=reason):
        generate(gw, doc, req, plan, lambda _: None)
    assert gw.calls == 1


def test_preserve_supported_units_dates_and_multiple_refs():
    check_values(
        [
            {"text": "演练耗费1020万元，提升12.5%（t1）。", "refs": ["t1"]},
            {"text": "下周一确认6月10日交付。", "refs": ["t1", "t2"]},
        ],
        {r["id"]: r for r in fixture_doc()["turns"]},
    )


def test_last_critical_hit_survives_window_and_files_are_isolated(monkeypatch):
    doc = fixture_doc()
    turns = [
        {"id": f"t{i}", "text": "测试资料。" * 115, "speaker": None, "part": 0}
        for i in range(1, 91)
    ]
    turns[-1].update(text="最后更正，发布日改到下周一。", part=1)
    doc["turns"] = turns
    monkeypatch.setattr(
        "meeting_agent.studio.intelligence.rank",
        lambda *_: [turns[-1], *turns[:75:4]],
    )
    req, plan = ask(doc, Fake())
    ids = plan.preview["refs"]
    assert len(plan.windows) == 1
    assert ids == [t["id"] for t in plan.turns]
    assert 20 <= len(ids) < 60
    assert ids[-1] == "t90" and "t89" not in ids
    assert plan.preview["max_requests"] == 1 and plan.preview["total_turns"] == 90
    assert [k[0] for k in plan.windows[0]] == ids


@pytest.mark.parametrize(
    "owner", ["I", "them", "我", "团队", "你们", "Tbd", "SPEAKER_03", "发言人 5"]
)
def test_placeholder_is_never_a_confirmed_assignee(owner):
    with pytest.raises(ValidationError):
        Selection(refs=["t1"], title="整理测试记录", owner=owner)


def test_ai_minutes_cannot_strengthen_tentative_or_revoked_work():
    sample = Excerpt(
        case="revoked",
        question="test",
        passages=[
            "#action send minutes",
            "#undo",
            "Removing item from minutes: #action : send minutes",
            "I'll try to prepare the slides.",
        ],
    )
    d = doc_for(sample)
    d["turns"][2]["speaker"] = "opendevmeet"
    gw = Fake(
        {
            "summary": [{"text": "Review", "refs": ["t4"]}],
            "actions": [
                {"text": "send minutes", "refs": ["t1"]},
                {"text": "prepare slides", "refs": ["t4"]},
            ],
            "decisions": [],
            "risks": [],
            "questions": [],
            "proposals": [],
            "changes": [],
        }
    )
    req = ToolRequest(
        tool="minutes", model="test", base_revision=0, source_revision=d["source_revision"]
    )
    plan = prepare(d, req, gw, "ws")
    result = generate(gw, d, req, plan, lambda _: None)
    assert result["actions"] == []
    assert result["questions"][0]["refs"] == ["t4"]
    assert result["changes"][0]["refs"] == ["t1", "t2", "t3"]


def test_compression_changes_only_the_selected_instruction_and_consent():
    from meeting_agent.studio.intelligence import CONDENSE, POLICY, QUESTION
    from scripts.public_eval.blind_model import ASK
    from scripts.public_eval.pair_prompt import CONDENSE as FROZEN

    class Recording(Fake):
        def complete(self, model, system, data, *_):
            self.system, self.data = system, data
            return super().complete()

    doc = fixture_doc()
    gateway = Recording({"items": [{"text": "6月10日交付。", "refs": ["t2"]}]})
    req, plan = ask(doc, gateway, ASK)
    assert not req.condense and not plan.preview["condense"]
    original = generate(gateway, doc, req, plan, lambda _: None)
    data = gateway.data
    assert gateway.system == POLICY + QUESTION
    assert not original.get("condense")

    brief = req.model_copy(update={"condense": True})
    revised = prepare(doc, brief, gateway, "independent")
    assert revised.preview["condense"]
    assert revised.preview["preview_hash"] != plan.preview["preview_hash"]
    assert revised.preview["disclosure"] == plan.preview["disclosure"]
    assert revised.preview["max_requests"] == plan.preview["max_requests"] == 1
    result = generate(gateway, doc, brief, revised, lambda _: None)
    assert gateway.system == POLICY + QUESTION + FROZEN
    assert CONDENSE == FROZEN
    assert gateway.data == data
    assert result["condense"] and result["items"] == original["items"]
    assert gateway.calls == 2

    gateway.answer = {"items": [{"text": "6月18日交付。", "refs": ["t2"]}]}
    with pytest.raises(AgentError, match="unverified"):
        generate(gateway, doc, brief, revised, lambda _: None)


def test_compression_opt_in_requires_a_question_and_strict_boolean():
    doc = fixture_doc()
    gateway = Fake()
    base = {"source_revision": doc["source_revision"], "base_revision": 0, "model": "test"}
    with pytest.raises(ValidationError):
        ToolRequest(**base, tool="ask", question="改写", condense="yes")
    for tool, draft in (("minutes", ""), ("verify", "核对")):
        req = ToolRequest(**base, tool=tool, draft=draft, condense=True)
        with pytest.raises(AgentError, match="invalid_tool_input"):
            prepare(doc, req, gateway, "independent")


def test_scope_mode_binds_preview_without_sending_more_information():
    doc = fixture_doc()
    gateway = Fake()
    req, plan = ask(doc, gateway, "要做什么")
    assert plan.preview["strict_evidence"] is False
    strict = req.model_copy(update={"strict_evidence": True})
    other = prepare(doc, strict, gateway, "independent")
    assert other.preview["strict_evidence"] is True
    assert other.preview["disclosure"] == plan.preview["disclosure"]
    assert other.preview["preview_hash"] != plan.preview["preview_hash"]
    assert other.preview["max_requests"] == plan.preview["max_requests"]
    with pytest.raises(ValidationError):
        ToolRequest(**{**req.model_dump(), "strict_evidence": "false"})
    invalid = strict.model_copy(update={"tool": "minutes", "question": ""})
    with pytest.raises(AgentError, match="invalid_tool_input"):
        prepare(doc, invalid, gateway, "independent")


def test_balanced_is_per_request_mutually_exclusive_and_local():
    from meeting_agent.studio.rewrite import RewriteRequest

    doc = fixture_doc()
    gateway = Fake()
    req, plan = ask(doc, gateway, "要做什么")
    selected = ToolRequest(**(req.model_dump() | {"balanced_evidence": True}))
    balanced = prepare(doc, selected, gateway, "independent")
    assert balanced.preview["balanced_evidence"] is True
    assert balanced.preview["preview_hash"] != plan.preview["preview_hash"]
    assert balanced.preview["disclosure"] == plan.preview["disclosure"]
    assert balanced.preview["max_requests"] == plan.preview["max_requests"]
    for invalid in [
        {"balanced_evidence": "true"},
        {"balanced_evidence": True, "strict_evidence": True},
    ]:
        with pytest.raises(ValidationError):
            ToolRequest(**(req.model_dump() | invalid))
        with pytest.raises(ValidationError):
            RewriteRequest(
                ref="t1", base_revision=0, source_revision=doc["source_revision"], **invalid
            )
    wrong = selected.model_copy(update={"tool": "minutes", "question": ""})
    with pytest.raises(AgentError, match="invalid_tool_input"):
        prepare(doc, wrong, gateway, "independent")
