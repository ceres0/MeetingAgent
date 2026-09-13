from copy import deepcopy

import pytest

from meeting_agent.schemas import Chunk
from meeting_agent.validation import GROUNDING_LIMITATIONS, validate_draft


@pytest.fixture
def evidence():
    text = "  行动：补充回归测试；负责人：王敏；截止：周五。\n李明负责整理验收记录。  "
    return [Chunk(chunk_id="selected", meeting_id="m1", ordinal=0, text=text,
                  line_start=1, line_end=2, char_start=0, char_end=len(text))]


@pytest.fixture
def draft():
    return {
        "answer": [{"text": "王敏负责补充回归测试。", "citations": [{
            "chunk_id": "selected", "quote": "行动：补充回归测试；负责人：王敏；截止：周五。",
        }]}],
        "actions": [{"title": "补充回归测试", "owner": "王敏", "due_date": "周五",
                     "citations": [{"chunk_id": "selected", "quote": "行动：补充回归测试；负责人：王敏；截止：周五。"}]}],
        "uncertainties": [], "insufficient_evidence": False,
    }


def test_accepts_verbatim_grounded_action(evidence, draft):
    assert validate_draft(draft, evidence, mode="actions") == []


def test_whitespace_is_not_silently_normalized(evidence, draft):
    draft["answer"][0]["citations"][0]["quote"] = evidence[0].text
    assert validate_draft(draft, evidence, mode="actions") == []
    draft["answer"][0]["citations"][0]["quote"] = evidence[0].text.replace("\n", " ")
    assert "answer[0].citations[0].quote_not_verbatim" in validate_draft(draft, evidence, mode="actions")


def test_existing_but_unretrieved_chunk_is_not_accepted(evidence, draft):
    draft["actions"][0]["citations"][0]["chunk_id"] = "real-but-not-selected"
    errors = validate_draft(draft, evidence, mode="actions")
    assert "actions[0].citations[0].chunk_not_in_context" in errors
    assert "actions[0].owner_not_in_own_evidence" in errors


@pytest.mark.parametrize("field,value,error", [
    ("owner", None, "owner_missing_requires_clarification"),
    ("owner", "李明", "owner_not_in_own_evidence"),
    ("due_date", "2026-09-11", "due_date_not_in_own_evidence"),
])
def test_owner_and_date_require_own_valid_evidence(evidence, draft, field, value, error):
    draft["actions"][0][field] = value
    assert f"actions[0].{error}" in validate_draft(draft, evidence, mode="actions")


def test_another_actions_quote_cannot_support_owner(evidence, draft):
    second = deepcopy(draft["actions"][0])
    second.update(title="整理验收记录", owner="李明", due_date=None)
    second["citations"][0]["quote"] = "李明负责整理验收记录。"
    draft["actions"].append(second)
    draft["actions"][0]["owner"] = "李明"
    assert "actions[0].owner_not_in_own_evidence" in validate_draft(draft, evidence, mode="actions")


def test_qa_rejects_actions(evidence, draft):
    assert "qa.actions_forbidden" in validate_draft(draft, evidence, mode="qa")


def test_absence_of_evidence_requires_honest_abstention():
    assert validate_draft({"insufficient_evidence": True}, []) == []
    assert "draft.no_evidence_requires_abstention" in validate_draft({}, [])


def test_abstention_cannot_smuggle_assertions(evidence, draft):
    draft["insufficient_evidence"] = True
    assert "draft.abstention_must_not_assert_content" in validate_draft(draft, evidence, mode="actions")


def test_verbatim_is_explicitly_not_semantic_entailment(evidence, draft):
    # Deliberately demonstrates the limitation instead of claiming this detects it.
    draft["answer"][0]["text"] = "王敏已经完成了全部测试。"
    assert validate_draft(draft, evidence, mode="actions") == []
    assert any("不证明" in limitation and "语义" in limitation for limitation in GROUNDING_LIMITATIONS)


def test_invalid_schema_uses_safe_codes():
    assert validate_draft({"extra": "SECRET"}, []) == ["draft.invalid_schema"]
