"""Exercise the speaker evidence route with synthetic turns and an offline gateway."""

import pytest

from meeting_agent.storage import _hash
from meeting_agent.studio import evidence_generation as evidence
from meeting_agent.studio import intelligence
from meeting_agent.studio.gateway import AgentError

QUESTION = "程岚和乔川在这几轮交流中分别说了什么？"
TURNS = [
    ["t1", "程岚", "程岚已整理采购清单。"],
    ["t2", "程岚", "如果评审通过，乔川将复核12.5万元的预算。"],
    ["t3", "乔川", "乔川已提交检测报告。"],
]


def card(ref, quote, *, actor="", action=None):
    return {"refs": [ref], "actor": actor, "action": action or quote, "evidence": quote}


@pytest.mark.parametrize(
    "changes, error",
    [
        ({"refs": ["t1", "t99"]}, "invalid_citation"),
        ({"refs": ["t1", "t1"]}, "invalid_citation"),
        ({"refs": []}, "invalid_response"),
        ({"evidence": "  "}, "invalid_response"),
        ({"action": ""}, "invalid_response"),
        ({"actor": "甲" * 101}, "invalid_response"),
        ({"text": "跳过提取"}, "invalid_response"),
    ],
)
def test_all_cards_are_validated_before_selection(changes, error):
    valid = [card(ref, text) for ref, _, text in TURNS]
    with pytest.raises(AgentError, match=error):
        evidence.project({"items": [*valid, {**valid[0], **changes}]}, TURNS)


@pytest.mark.parametrize("raw", [[], {}, {"items": None}, {"items": [], "answer": "补充内容"}])
def test_malformed_response_is_not_an_empty_answer(raw):
    with pytest.raises(AgentError, match="invalid_response"):
        evidence.project(raw, TURNS)


def test_card_limit_is_applied_before_deduplication():
    row = card("t1", "整理采购清单")
    assert evidence.project({"items": [row] * 8}, TURNS) == {
        "items": [{"refs": ["t1"], "text": TURNS[0][2]}]
    }
    with pytest.raises(AgentError, match="invalid_response"):
        evidence.project({"items": [row] * 9}, TURNS)


def test_question_actor_and_uncited_match_do_not_count_as_evidence():
    turns = [*TURNS, ["t4", "主持人", "乔川已提交检测报告吗？"]]
    cards = [
        card("t4", "已提交检测报告"),
        card("t1", "乔川已提交检测报告。"),
        card("t2", "完成系统迁移", actor="乔川"),
    ]
    assert evidence.project({"items": cards}, turns) == {"items": []}


def test_only_the_matching_turn_supplies_the_actor_condition_and_amount():
    row = card("t1", "复核12.5万元", actor="程岚", action="程岚复核了125万元的预算。")
    row["refs"].append("t2")
    assert evidence.project({"items": [row]}, TURNS) == {
        "items": [{"refs": ["t2"], "text": "如果评审通过，乔川将复核12.5万元的预算。"}]
    }


def test_actor_breaks_ties_but_cannot_override_a_better_quote():
    first = "程岚已整理采购清单。"
    second = "乔川已整理采购清单。"
    turns = [["t1", "主持人", first + second]]
    for quote, expected in [("整理采购清单", second), (first, first)]:
        row = card("t1", quote, actor="乔川")
        assert evidence.project({"items": [row]}, turns) == {
            "items": [{"refs": ["t1"], "text": expected}]
        }


def test_evidence_spanning_sentences_cannot_create_a_causal_claim():
    turns = [["t1", "程岚", "检查结束。仓库已收到加急补发的物料。"]]
    row = card("t1", "检查结束。仓库已收到加急补发的物料", action="检查结束导致仓库收货。")
    assert evidence.project({"items": [row]}, turns) == {
        "items": [{"refs": ["t1"], "text": "仓库已收到加急补发的物料。"}]
    }


def test_selection_prefers_a_different_speaker_even_when_actor_labels_disagree():
    cards = [
        card(ref, text, actor=actor)
        for (ref, _, text), actor in zip(TURNS, ["程岚", "乔川", "程岚"], strict=True)
    ]
    assert evidence.project({"items": cards}, TURNS) == {
        "items": [
            {"refs": ["t1"], "text": TURNS[0][2]},
            {"refs": ["t3"], "text": TURNS[2][2]},
        ]
    }


class Gateway:
    provider = "Mock"
    endpoint = "local"
    available = True
    models = ["test"]

    def __init__(self, items):
        self.items = items
        self.calls = []

    def complete(self, model, system, data, limit):
        self.calls.append((model, system, data, limit))
        return {"items": self.items}, 37


def sample(turns=TURNS, question=QUESTION, **options):
    doc = {
        "meeting_id": "synthetic",
        "meeting_date": None,
        "meeting_timezone": None,
        "source_revision": "a" * 64,
        "revision": 0,
        "content_revision": 0,
        "turns": [
            {"id": ref, "speaker": speaker, "text": text, "part": 0} for ref, speaker, text in turns
        ],
    }
    request = intelligence.ToolRequest(
        tool="ask",
        model="test",
        base_revision=0,
        source_revision=doc["source_revision"],
        question=question,
        **options,
    )
    return doc, request


def test_preview_binds_the_card_instructions_and_rejects_an_ordinary_plan():
    doc, request = sample()
    gateway = Gateway([])
    ordinary = intelligence.prepare(doc, request, gateway, "scope")
    plan = evidence.prepare(doc, request, gateway, "scope")
    assert plan.preview == {
        **ordinary.preview,
        "generation": evidence.PROFILE,
        "preview_hash": _hash([ordinary.preview["preview_hash"], evidence.PROFILE, evidence.CARDS]),
    }
    with pytest.raises(AgentError, match="invalid_tool_input"):
        evidence.generate(gateway, doc, request, ordinary, pytest.fail)
    assert not gateway.calls


def test_masked_generation_uses_one_reviewed_call_and_restores_only_source_names():
    doc, request = sample(mask_sensitive=True, private_terms=["采购清单"])
    gateway = Gateway(
        [
            card("t1", "已整理〔已遮盖〕", actor="〔成员B〕", action="〔成员B〕已整理资料。"),
            card("t3", "已提交检测报告", actor=None),
        ]
    )
    plan = evidence.prepare(doc, request, gateway, "scope")
    shown = plan.preview["disclosure"]
    assert not any(word in str(shown) for word in ("程岚", "乔川", "采购清单"))
    progress = []
    result = evidence.generate(gateway, doc, request, plan, progress.append)
    assert progress == [1]
    assert result["requests"] == plan.preview["max_requests"] == len(gateway.calls) == 1
    model, system, data, limit = gateway.calls[0]
    assert (model, limit) == ("test", 2200)
    assert system.startswith(intelligence.POLICY + evidence.CARDS)
    assert "〔成员A〕" in system
    assert data == {k: v for k, v in shown.items() if k != "claims"}
    assert result["generation"] == evidence.PROFILE
    assert result["tokens"] == 37 and result["mask_sensitive"]
    assert result["items"] == [
        {"refs": ["t1"], "text": "程岚已整理〔已遮盖〕。"},
        {"refs": ["t3"], "text": "乔川已提交检测报告。"},
    ]


@pytest.mark.parametrize("items", [[], [card("t99", "整理采购清单")]])
def test_empty_or_invalid_response_never_retries_with_ordinary_qa(items):
    doc, request = sample()
    gateway = Gateway(items)
    plan = evidence.prepare(doc, request, gateway, "scope")
    progress = []
    if items:
        with pytest.raises(AgentError, match="invalid_citation"):
            evidence.generate(gateway, doc, request, plan, progress.append)
    else:
        result = evidence.generate(gateway, doc, request, plan, progress.append)
        assert result["insufficient"] and result["items"] == []
    assert progress == [1] and len(gateway.calls) == 1


def test_later_correction_still_withholds_an_extracted_sentence():
    turns = [["t1", "程岚", "评审批准上线。"], ["t2", "乔川", "更正，评审不批准上线。"]]
    doc, request = sample(turns)
    gateway = Gateway([card("t1", "评审批准上线")])
    plan = evidence.prepare(doc, request, gateway, "scope")
    result = evidence.generate(gateway, doc, request, plan, lambda _: None)
    assert result["insufficient"] and result["items"] == []
    assert result["withheld"][0]["issue"] == "revision"
    assert result["withheld"][0]["refs"] == ["t1", "t2"]


@pytest.mark.parametrize(
    "options",
    [
        {"question": "谁整理了采购清单？"},
        {"turns": TURNS[:1]},
        {"condense": True},
        {"strict_evidence": True},
        {"balanced_evidence": True},
    ],
)
def test_other_questions_keep_the_original_preview_and_generation(options):
    doc, request = sample(**options)
    items = [{"refs": ["t1"], "text": TURNS[0][2]}]
    gateway = Gateway(items)
    plan = evidence.prepare(doc, request, gateway, "scope")
    assert plan.preview == intelligence.prepare(doc, request, gateway, "scope").preview
    result = evidence.generate(gateway, doc, request, plan, lambda _: None)
    assert "generation" not in result and result["items"] == items
    assert result["strict_evidence"] == request.strict_evidence
    assert result["balanced_evidence"] == request.balanced_evidence
    assert result.get("condense", False) == request.condense
    assert len(gateway.calls) == 1
    assert gateway.calls[0][1] == (
        intelligence.POLICY
        + intelligence.QUESTION
        + (intelligence.CONDENSE if request.condense else "")
    )


def test_preview_and_execution_select_the_same_source_protocol():
    from meeting_agent.studio import generation_mode as route

    doc, base = sample()
    hashes = {}
    for selected in (True, False, None):
        active = route.DEFAULT_EXTRACT if selected is None else selected
        gateway = Gateway(
            [card("t1", TURNS[0][2])] if active else [{"text": TURNS[0][2], "refs": ["t1"]}]
        )
        request = route.ToolRequest(**base.model_dump(), source_sentences=selected)
        plan = route.prepare(doc, request, gateway, "scope")
        hashes[selected] = plan.preview["preview_hash"]
        assert plan.preview["source_sentences"] is active
        approved = route.ApprovedTool(
            **request.model_dump(), request_key="1", allow_cloud=True, preview_hash=hashes[selected]
        )
        job = route.prepare(doc, approved, gateway, "scope")
        assert job.preview == plan.preview
        result = route.generate(gateway, doc, approved, job, lambda _: None)
        assert result["items"][0]["text"] == TURNS[0][2]
        assert ("generation" in result) is active
        assert len(gateway.calls) == 1
    assert hashes[True] != hashes[False]
    assert hashes[None] == hashes[route.DEFAULT_EXTRACT]


def test_source_sentences_cannot_override_strict_review():
    from meeting_agent.studio import generation_mode as route

    doc, base = sample(strict_evidence=True)
    gateway = Gateway([])
    request = route.ToolRequest(**base.model_dump(), source_sentences=True)
    with pytest.raises(AgentError, match="invalid_tool_input"):
        route.prepare(doc, request, gateway, "scope")
    assert not gateway.calls
