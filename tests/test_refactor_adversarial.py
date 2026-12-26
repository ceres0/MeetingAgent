"""Adversarial M0 review regressions: real Workflow/Store, offline ModelPort only.

These tests extend the supplied acceptance fixtures. They verify engineering
boundaries and must not be reported as L4 semantic model validation.
"""

import json
from collections import Counter
from pathlib import Path

import pytest

from meeting_agent.provider import FakeModel
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Conflict, Forbidden, Store
from meeting_agent.workflow import Workflow


def source_fixture(identifier):
    path = Path(__file__).parents[1] / "docs/refactor_plan/synthetic_meetings.json"
    item = next(row for row in json.loads(path.read_text())["meetings"] if row["id"] == identifier)
    return MeetingInput(title=item["title"], transcript=item["source_text"],
                        meeting_date=item["meeting_datetime"][:10],
                        meeting_timezone=item["meeting_timezone"])


def grounded_action(unit):
    citation = {key: unit[key] for key in (
        "chunk_id", "quote", "meeting_id", "workspace_id", "source_revision",
        "char_start", "char_end", "line_start", "line_end") if key in unit}
    citation["evidence_id"] = unit["unit_id"]
    return {"item_id": "source-action", "title": "提交测试报告", "owner": "小王",
            "citations": [citation], "semantic_status": "confirmed",
            "field_support": {field: {"origin": "meeting_explicit", "support": "supported",
                                      "supporting_evidence_ids": [unit["unit_id"]]}
                              for field in ("title", "owner")}}


class ExtractionContractModel(FakeModel):
    def __init__(self, *, empty_object=False, drop_reconciliation=False):
        self.empty_object = empty_object
        self.drop_reconciliation = drop_reconciliation
        self.calls = Counter()

    def complete(self, stage, payload):
        self.calls[stage] += 1
        usage = {"provider": "scripted-offline", "requests": 1}
        if stage == "extract_window":
            if self.empty_object:
                return {}, usage
            units = [unit for unit in payload["evidence_units"] if "提交测试报告" in unit["quote"]]
            return {"actions": [grounded_action(unit) for unit in units]}, usage
        if stage == "reconcile_actions":
            return {"actions": [] if self.drop_reconciliation else payload["candidates"]}, usage
        return super().complete(stage, payload)


@pytest.mark.parametrize("failure", ["empty_object", "drop_reconciliation"])
def test_invalid_or_unaccounted_scan_results_never_claim_full_completion(tmp_path, failure):
    """AT-005 AT-007 AT-009 L2: malformed extraction and lost candidates fail closed."""
    store = Store(tmp_path / "business.db")
    model = ExtractionContractModel(**{failure: True})
    flow = Workflow(store, model, tmp_path / "checkpoints.db", refactor_enabled=True)
    try:
        meeting = store.create_meeting("local", source_fixture("FX05"))
        result = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"],
                            question="提取全部行动", mode="actions", task_type="full_actions"))
        assert model.calls["extract_window"] == 1
        if failure == "drop_reconciliation":
            assert model.calls["reconcile_actions"] >= 1
        assert result["status"] not in {"completed", "awaiting_approval"}
        assert not result.get("result", {}).get("coverage", {}).get("review_complete", False)
        assert store.get_proposal("local", result["run_id"]) is None
        assert store.list_tasks("local") == []
        ledger = store.get_refactor_run("local", result["run_id"])
        if failure == "empty_object":
            assert all(window["status"] != "extracted" for window in ledger["windows"])
    finally:
        flow.close()
        store.close()


def test_explicit_targeted_scope_wins_over_all_word_in_question(tmp_path):
    """AT-004 L2: 'all' inside an explicitly limited request cannot expand scope."""
    store = Store(tmp_path / "business.db")
    model = ExtractionContractModel()
    flow = Workflow(store, model, tmp_path / "checkpoints.db", refactor_enabled=True)
    try:
        meeting = store.create_meeting("local", source_fixture("FX02"))
        result = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"],
                            question="仅整理测试记录中的所有行动", mode="actions", scope="targeted"))
        assert store.get_run("local", result["run_id"])["task_type"] == "targeted_actions"
        assert model.calls["extract_window"] == 0
        assert store.get_refactor_run("local", result["run_id"])["windows"] == []
    finally:
        flow.close()
        store.close()


def test_store_rechecks_missing_field_provenance_before_creating_tasks(tmp_path):
    """AT-023 AT-024 L2: valid quotes alone cannot authorize an invented owner."""
    store = Store(tmp_path / "business.db")
    try:
        meeting = store.create_meeting("local", source_fixture("FX05"))
        run, _ = store.create_run("local", RunRequest(meeting_id=meeting["meeting_id"],
                                 question="提取行动", mode="actions"))
        chunk = next(chunk for chunk in store.get_chunks("local", meeting["meeting_id"])
                     if "提交测试报告" in chunk.text)
        action = {"title": "提交测试报告", "owner": "原文不存在的负责人",
                  "citations": [{"chunk_id": chunk.chunk_id, "quote": chunk.text}]}
        with pytest.raises((Forbidden, Conflict, ValueError)):
            proposal = store.save_versioned_proposal("local", run["run_id"], [action])
            store.decide_proposal("local", run["run_id"], proposal["proposal_hash"], "approve",
                                  actor_id="offline-auditor", revision=1)
            store.execute_proposal("local", run["run_id"], proposal["proposal_hash"],
                                   actor_id="offline-auditor", revision=1)
        assert store.list_tasks("local") == []
        assert not any(event["event"] == "proposal_execution_committed"
                       for event in store.list_events("local", run["run_id"]))
    finally:
        store.close()


@pytest.mark.parametrize("entry", ["save", "decide", "execute"])
def test_legacy_store_entrypoints_cannot_bypass_versioned_run_contract(tmp_path, entry):
    """AT-029 AT-043 L2: refactor metadata forbids a legacy approval bypass."""
    store = Store(tmp_path / "business.db")
    try:
        meeting = store.create_meeting("local", source_fixture("FX05"))
        run, _ = store.create_run("local", RunRequest(meeting_id=meeting["meeting_id"],
                                 question="提取行动", mode="actions"))
        chunk = next(chunk for chunk in store.get_chunks("local", meeting["meeting_id"])
                     if "提交测试报告" in chunk.text)
        actions = [{"title": "提交测试报告", "owner": "原文不存在的负责人",
                    "citations": [{"chunk_id": chunk.chunk_id, "quote": chunk.text}]}]
        proposal = None
        if entry != "save":
            proposal = store.save_proposal("local", run["run_id"], actions)
        if entry == "execute":
            store.decide_proposal("local", run["run_id"], proposal["proposal_hash"], "approve")
        with pytest.raises((Forbidden, Conflict, ValueError)):
            store.initialize_refactor_run("local", run["run_id"], {}, {"model_calls": 8})
            if entry == "save":
                store.save_proposal("local", run["run_id"], actions)
            elif entry == "decide":
                store.decide_proposal("local", run["run_id"], proposal["proposal_hash"], "approve")
            else:
                store.execute_proposal("local", run["run_id"], proposal["proposal_hash"])
        assert store.list_tasks("local") == []
    finally:
        store.close()


def test_legacy_approval_cannot_execute_after_its_source_changes(tmp_path):
    """AT-031 AT-050 L2: old hashes cannot silently authorize changed live source."""
    path = tmp_path / "business.db"
    store = Store(path)
    try:
        meeting = store.create_meeting("local", source_fixture("FX05"))
        run, _ = store.create_run("local", RunRequest(meeting_id=meeting["meeting_id"],
                                 question="提取行动", mode="actions"))
        chunk = next(chunk for chunk in store.get_chunks("local", meeting["meeting_id"])
                     if "提交测试报告" in chunk.text)
        proposal = store.save_proposal("local", run["run_id"], [{
            "title": "提交测试报告", "owner": "小王",
            "citations": [{"chunk_id": chunk.chunk_id, "quote": chunk.text}],
        }])
        store.decide_proposal("local", run["run_id"], proposal["proposal_hash"], "approve")
        # Emulate a legacy external writer or mismatched restore; there is no
        # source-edit API. Only this synthetic temporary database is mutated.
        with store._connection(write=True) as connection:
            connection.execute("UPDATE meetings SET transcript=? WHERE meeting_id=?", (
                "主持人：原提交测试报告任务取消，旧内容不能继续批准。", meeting["meeting_id"],
            ))
        store.close()
        store = Store(path)
        with pytest.raises((Forbidden, Conflict, ValueError)):
            store.execute_proposal("local", run["run_id"], proposal["proposal_hash"])
        assert store.list_tasks("local") == []
        assert store.get_proposal("local", run["run_id"])["proposal_hash"] == proposal["proposal_hash"]
    finally:
        store.close()


def test_source_identity_uses_exact_second_occurrence_and_rejects_ambiguous_match(tmp_path):
    """AT-022 AT-036 L1 L2: repeated text must not alias the first source occurrence."""
    store = Store(tmp_path / "business.db")
    try:
        phrase = "王敏：完成报告。"
        meeting = store.create_meeting("local", MeetingInput(title="重复原文定位", transcript=phrase * 2))
        run, _ = store.create_run("local", RunRequest(meeting_id=meeting["meeting_id"],
                                 question="提取行动", mode="actions"))
        chunk = store.get_chunks("local", meeting["meeting_id"])[0]
        assert chunk.text == phrase * 2
        source = store.get_meeting("local", meeting["meeting_id"])

        def action(offset):
            citation = {"chunk_id": chunk.chunk_id, "quote": phrase,
                        "source_revision": source["source_revision"]}
            if offset is not None:
                citation.update(char_start=offset, char_end=offset + len(phrase))
            return {"title": "完成报告", "citations": [citation]}

        with store._connection() as connection:
            first, first_anchors = store._source_action(connection, "local", run, source, action(0))
            second, second_anchors = store._source_action(connection, "local", run, source, action(len(phrase)))
            ambiguous, _ = store._source_action(connection, "local", run, source, action(None))
        assert first != second
        assert first_anchors[0][0] == phrase.index("完成报告")
        assert second_anchors[0][0] == len(phrase) + phrase.index("完成报告")
        assert ambiguous is None
    finally:
        store.close()


class FailedConfigurationModel(FakeModel):
    def __init__(self, model_name):
        self.model_name = model_name
        self.calls = 0

    def _configuration(self):
        return {"model": self.model_name}

    def complete(self, stage, payload):
        self.calls += 1
        raise RuntimeError("offline injected provider failure")


def test_recovery_cannot_silently_change_frozen_model_configuration(tmp_path):
    """AT-015 L2: retry after reconstruction must respect frozen model inputs."""
    store = Store(tmp_path / "business.db")
    first_model = FailedConfigurationModel("offline-model-a")
    checkpoint = tmp_path / "checkpoints.db"
    first = Workflow(store, first_model, checkpoint, refactor_enabled=True)
    recovered = None
    try:
        meeting = store.create_meeting("local", source_fixture("FX05"))
        run = first.start("local", RunRequest(meeting_id=meeting["meeting_id"],
                          question="小王负责什么？", mode="qa", task_type="targeted_qa"))
        assert first_model.calls == 1 and run["status"] == "failed"
        frozen = store.get_refactor_run("local", run["run_id"])["metadata"]["config_fingerprint"]
        first.close()
        changed_model = FailedConfigurationModel("offline-model-b")
        recovered = Workflow(store, changed_model, checkpoint, refactor_enabled=True)
        try:
            recovered.retry("local", run["run_id"])
        except (Conflict, Forbidden):
            pass
        assert changed_model.calls == 0
        assert store.get_refactor_run("local", run["run_id"])["metadata"]["config_fingerprint"] == frozen
        assert store.list_tasks("local") == []
    finally:
        first.close()
        if recovered is not None:
            recovered.close()
        store.close()
