import json

import pytest

from meeting_agent.studio.checks import check_draft
from meeting_agent.studio.claim_guard import MAX_INFERENCES, ClaimGuard, check_result
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import KINDS, ToolRequest, generate, prepare
from meeting_agent.studio.meaning import meaning_issue
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def transcript(content):
    m, parts = normalize(Intake(parts=[{"content": content}]))
    return document(
        {**m.model_dump(mode="json"), "meeting_id": "fixture", "source_revision": "a" * 64},
        parts,
        [],
    )


class TestSource:
    provider = "test"
    endpoint = "local"
    available = True
    models = ["demo"]

    def complete(self, *args):
        return self.response, 10


def exercise(doc, tool, packet, verifier=None, mask=False, **kwargs):
    service = TestSource()
    service.response = packet
    p = ToolRequest(
        source_revision=doc["source_revision"],
        base_revision=0,
        mask_sensitive=mask,
        tool=tool,
        model="demo",
        **kwargs,
    )
    plan = prepare(doc, p, service, "test", verifier)
    return generate(service, doc, p, plan, lambda _: None, verifier)


@pytest.mark.parametrize(
    ("quote", "claim", "expected"),
    [
        ("评审结论是不批准上线，继续内部测试。", "评审批准上线。", "polarity"),
        ("The release was not approved.", "The release was approved.", "polarity"),
        ("The proposal was rejected.", "The proposal was approved.", "polarity"),
        ("评审批准上线。", "评审不批准上线。", "polarity"),
        ("我建議下一季成立專案小組。", "決定下一季成立專案小組。", "modality"),
        ("是否批准上线？", "批准上线。", "question"),
        ("如果验收通过，就通知客户。", "通知客户。", "condition"),
        ("Only after the review, publish the report.", "Publish the report.", "condition"),
        ("测试已经完成，评审尚未完成。", "评审已经完成。", "state"),
        ("林静负责整理发票，陈林负责检查账单。", "陈林负责整理发票。", "actor"),
        ("由李宁负责验收流程。", "王琳负责验收流程。", "actor"),
        ("甲负责核验报告，乙负责寄出材料。", "乙负责核验报告。", "actor"),
        ("本次没有批准上线。", "本次不批准上线。", None),
        ("评审未通过。可以继续内部测试。", "可以继续内部测试。", None),
        ("新城店可以上线，东城区不允许上线。", "新城店可以上线。", None),
        ("若许可下发，可以试点。", "如果许可下发，可以试点。", None),
        ("委员会建议延后，等待复核。", "委员会建议延后。", None),
        ("评审否决了提案。", "评审否决了提案。", None),
    ],
)
def test_clause_aware_reasons(quote, claim, expected):
    assert meaning_issue(claim, [quote]) == expected


def test_inverted_claim_is_quarantined_with_references_and_other_answer_survives():
    doc = transcript("李宁：评审结论是不批准上线，继续内部测试。")
    bad = {"text": "评审批准上线。", "refs": ["t1"]}
    good = {"text": "继续内部测试。", "refs": ["t1"]}
    for rows in ([bad, good], [bad]):
        result = exercise(doc, "ask", {"items": rows}, question="评审是否批准上线？", mask=True)
        assert result["withheld"][0]["refs"] == ["t1"]
        assert result["withheld"][0]["issue"] == "polarity"
        assert bad["text"] not in json.dumps(result, ensure_ascii=False)
        assert result["items"] == ([good] if len(rows) == 2 else [])
        assert result["total"] == len(rows) - 1
        assert result["insufficient"] == (len(rows) == 1)
    for bad, code in (
        ({"text": "测试了38次。", "refs": ["t1"]}, "unverified_number"),
        ({"text": "评审不批准上线。", "refs": ["t3"]}, "invalid_citation"),
    ):
        with pytest.raises(AgentError, match=code):
            exercise(doc, "ask", {"items": [bad]}, question="评审是否批准上线？")


def test_later_explicit_contradiction_is_a_local_review_link():
    doc = transcript("赵：评审批准上线。\n贺：更正，评审不批准上线。")
    row = {"text": "评审批准上线。", "refs": ["t1"]}
    result = exercise(doc, "ask", {"items": [row]}, question="可以上线吗？")
    assert result["withheld"][0]["issue"] == "revision"
    assert result["withheld"][0]["refs"] == ["t1", "t2"]
    latest = {"text": "评审不批准上线。", "refs": ["t2"]}
    assert exercise(doc, "ask", {"items": [latest]}, question="可以上线吗？")["items"] == [latest]


def test_action_decision_summary_and_suggestion_do_not_bypass_check():
    doc = transcript(
        "陈林：林静负责整理发票，陈林负责检查账单。\n李宁：会议建议延后交付。\n夏：评审不批准上线。"
    )
    packet = {k: [] for k in KINDS}
    packet.update(
        summary=[{"text": "评审批准上线。", "refs": ["t3"]}],
        decisions=[{"text": "会议建议延后交付。", "refs": ["t2"]}],
        actions=[
            {
                "text": "整理发票",
                "refs": ["t1"],
                "owner": "陈林",
                "due_raw": None,
                "condition": None,
            }
        ],
    )
    result = exercise(doc, "minutes", packet)
    assert result["actions"] == result["decisions"] == result["summary"] == []
    assert {v["issue"] for v in result["withheld"]} == {"actor", "polarity", "modality"}
    for kind, suggestion in [("aligned", ""), ("conflict", "评审批准上线。")]:
        review = exercise(
            doc,
            "verify",
            {
                "lines": [
                    {
                        "id": "c1",
                        "refs": ["t3"],
                        "kind": kind,
                        "suggestion": suggestion,
                        "reason": "复核",
                    }
                ]
            },
            draft="评审批准上线。",
        )
        row = review["lines"][0]
        assert row["semantic_issue"] == "polarity"
        assert row["kind"] != "aligned" and not row["suggestion"]
    local = check_draft("评审批准上线。", doc)["lines"][0]
    assert local["kind"] != "aligned"


def test_too_long_failure_and_call_cap_are_explicit():
    class Model:
        def __init__(self):
            self.items = []

        def score(self, quotes, claim):
            self.items.append((quotes, claim))
            if claim == "crash":
                raise RuntimeError("private text")
            if claim == "long":
                return None
            return [0.01, 0.08, 0.91]

    guard = ClaimGuard(Model())
    for i in range(25):
        reason = guard.review(f"value {i}", ["example"])
        assert reason == ("contradiction" if i < MAX_INFERENCES else None)
    assert guard.skipped == 25 - MAX_INFERENCES
    assert guard.review("value 0", ["example"]) == "contradiction"
    guard = ClaimGuard(Model())
    for text in ["long", "crash", "skip"]:
        assert guard.review(text, ["example"]) is None
    assert guard.summary() == {"failed": True, "not_scored": 3, "attempts": 2, "local_model": True}


def test_neutral_signal_never_promotes_an_answer():
    class Local:
        def score(self, quotes, claim):
            assert quotes == ["会议讨论预算"]
            return [0.10, 0.85, 0.05]

    result = {"items": [{"text": "选用新系统", "refs": ["t2"]}]}
    check_result(
        "ask",
        result,
        [{"id": "t1", "text": "其他项目"}, {"id": "t2", "text": "会议讨论预算"}],
        Local(),
    )
    assert result["withheld"][0]["issue"] == "weak_support" and result["insufficient"]


@pytest.mark.parametrize(
    ("source", "claim", "expected"),
    [
        ("批准发布？", "批准发布。", "question"),
        ("我们要现在发布吗？", "我们要现在发布。", "question"),
        ("Do we release now?", "We release now.", "question"),
        ("先验收，测试通过后才能上线。", "已经上线。", "condition"),
        ("第一版暂缓发布。", "第一版发布。", "state"),
        ("今天批准上线吗？", "今天批准上线吗？", None),
        ("审批同意了吗？", "有人问审批同意了吗。", None),
        ("今天批准上线吗？今天批准上线。", "今天批准上线。", None),
        (
            "Would we release the final report?",
            "They asked whether we release the final report.",
            None,
        ),
    ],
)
def test_interrogative_is_not_an_assertion(source, claim, expected):
    assert meaning_issue(claim, [source]) == expected


def test_question_assertion_is_removed_while_supported_answer_is_kept():
    doc = transcript("甲：评审批准发布？\n乙：评审仍在讨论。")
    a = exercise(
        doc,
        "ask",
        {
            "items": [
                {"refs": ["t1"], "text": "评审批准发布。"},
                {"refs": ["t2"], "text": "评审仍在讨论。"},
            ]
        },
        question="评审结论是什么？",
    )
    assert a["items"] == [{"refs": ["t2"], "text": "评审仍在讨论。"}]
    assert a["withheld"][0]["issue"] == "question"


def test_a_long_neutral_premise_requires_context_not_automatic_erasure():
    class Model:
        def score(self, quotes, claim):
            return [0.01, 0.97, 0.02]

    guard = ClaimGuard(Model())
    assert guard.review("已经提过这件事", ["材料很长" * 50]) is None
    assert guard.summary()["long_uncertain"] == 1
