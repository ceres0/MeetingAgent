"""Offline acceptance against the delivered inputs, real graph and SQLite.

Scripted semantic choices below are test inputs, not real-model validation.
Every extraction reads the evidence actually delivered to that model call.
"""
import json
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from meeting_agent.evidence_units import build_evidence_units, resolve_model_draft
from meeting_agent.provider import FakeModel, _before_attempt
from meeting_agent.schemas import Chunk, MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

SPEC = Path(__file__).resolve().parents[1] / "docs/refactor_plan"
FIXTURES = {item["id"]: item for item in json.loads((SPEC / "synthetic_meetings.json").read_text())["meetings"]}
CASES = {item["id"]: item for item in json.loads((SPEC / "acceptance_cases.json").read_text())["cases"]}


class ScriptedModel(FakeModel):
    def __init__(self):
        self.calls = Counter()
        self.payloads = []
        self.fail_window = None
        self.failure_done = False

    def complete(self, stage, payload):
        self.calls[stage] += 1
        self.payloads.append((stage, deepcopy(payload)))
        if stage == "extract_window":
            if self.fail_window == self.calls[stage] and not self.failure_done:
                self.failure_done = True
                raise RuntimeError("offline window failure")
            actions = []
            for unit in payload["evidence_units"]:
                for match in re.finditer(r'确认由(成员\d+)完成“([^”]+)”', unit["quote"]):
                    actions.append({"title": match[2], "owner": match[1], "evidence_ids": [unit["unit_id"]],
                        "field_support": {field: {"supporting_evidence_ids": [unit["unit_id"]]}
                                          for field in ("title", "owner")}})
            return resolve_model_draft({"actions": actions}, payload["evidence_units"]), {"requests": 1, "fake": True}
        return super().complete(stage, payload)


def setup_flow(tmp_path, fixture="FX08", model=None, **options):
    source = FIXTURES[fixture]
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title=source["title"], transcript=source["source_text"],
        meeting_date=source["meeting_datetime"][:10], meeting_timezone=source["meeting_timezone"]))
    config = {"refactor_enabled": True, "scan_window_chars": 800, "scan_overlap_chars": 120,
              "max_scan_windows": 64, **options}
    model = model or ScriptedModel()
    flow = Workflow(store, model, tmp_path / "checkpoints.sqlite", **config)
    return store, meeting, model, flow


def full_request(meeting, **options):
    return RunRequest(meeting_id=meeting["meeting_id"], question="整理全部行动", mode="actions", task_type="full_actions", **options)


def test_full_source_more_than_six_windows_preserves_all_twelve(tmp_path):
    """AT-003 AT-006 L2: FX08 real source windows, no final Top-K clipping."""
    assert CASES["AT-003"]["fixture_ids"] == ["FX08"]
    store, meeting, model, flow = setup_flow(tmp_path)
    try:
        run = flow.start("local", full_request(meeting))
        assert run["status"] == "awaiting_approval", run
        report = run["result"]["coverage"]
        assert report["window_count"] >= 8
        assert report["coverage_ratio"] == 1
        assert all(report[key] for key in ("scan_complete", "reconciliation_complete", "review_complete"))
        actions = store.get_proposal("local", run["run_id"])["actions"]
        assert {item["title"] for item in actions} == {f"提交模块{i:02}的检查清单" for i in range(1, 13)}
        assert len(actions) == 12
        assert model.calls["extract_window"] == report["window_count"]
        assert model.calls["review_batch"] >= 2
        events = store.list_events("local", run["run_id"])
        assert any(item["event"] == "scan.reconciled" for item in events)
        assert any(item["event"] == "scan.complete" for item in events)
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_failed_window_persists_and_only_unfinished_windows_resume(tmp_path):
    """AT-005 AT-014 L2: successful windows survive graph reconstruction."""
    model = ScriptedModel()
    model.fail_window = 3
    store, meeting, _, flow = setup_flow(tmp_path, model=model)
    run = flow.start("local", full_request(meeting))
    assert run["status"] == "failed"
    report = run["result"]["coverage"]
    assert 0 < report["coverage_ratio"] < 1
    windows = store.get_scan_windows("local", run["run_id"])
    assert windows[2]["status"] == "failed" and windows[2]["error"]
    assert not report["scan_complete"] and not report["review_complete"]
    assert store.get_proposal("local", run["run_id"]) is None
    successful = {w["window_id"] for w in windows if w["status"] == "extracted"}
    old_used = store.get_refactor_run("local", run["run_id"])["budget"]["model_calls"]["used"]
    flow.close()
    recovered_model = ScriptedModel()
    recovered = Workflow(store, recovered_model, tmp_path / "checkpoints.sqlite", refactor_enabled=False,
                         scan_window_chars=9900, max_model_calls=1)
    try:
        done = recovered.retry("local", run["run_id"])
        assert done["status"] == "awaiting_approval", done
        replayed = {payload["window"]["window_id"] for stage, payload in recovered_model.payloads if stage == "extract_window"}
        assert not successful & replayed
        assert done["result"]["budget"]["model_calls"]["limit"] == 512
        assert done["result"]["budget"]["model_calls"]["used"] > old_used
    finally:
        recovered.close()


@pytest.mark.parametrize("max_scan_windows,max_scan_candidates", [(1, 256), (64, 1)])
def test_scan_limits_are_explicit_incomplete_and_never_approvable(tmp_path, max_scan_windows, max_scan_candidates):
    """AT-008 L2: FX08 retains ledger and stops at window/candidate bounds."""
    store, meeting, model, flow = setup_flow(tmp_path, max_scan_windows=max_scan_windows, max_scan_candidates=max_scan_candidates)
    try:
        run = flow.start("local", full_request(meeting))
        assert run["status"] == "incomplete"
        assert run["result"]["terminal_reason"] in {"max_scan_windows", "max_scan_candidates"}
        assert not run["result"]["coverage"]["review_complete"]
        assert store.get_proposal("local", run["run_id"]) is None
        assert flow.retry("local", run["run_id"])["status"] == "incomplete"
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_targeted_qa_is_read_only(tmp_path):
    """AT-001 L2: FX01 uses QA nodes without approvals or full scanning."""
    store, meeting, model, flow = setup_flow(tmp_path, "FX01")
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question=FIXTURES["FX01"]["queries"][0]))
        assert run["status"] == "completed", run
        assert run["result"]["task_type"] == "targeted_qa"
        assert model.calls["extract_window"] == 0
        assert store.get_scan_windows("local", run["run_id"]) == []
        assert store.list_proposal_versions("local", run["run_id"]) == []
        assert store.list_tasks("local") == []
    finally:
        flow.close()


class GapModel(ScriptedModel):
    def complete(self, stage, payload):
        if stage == "plan":
            self.calls[stage] += 1
            return {"queries": [payload["question"]], "aspects": ["最终决定", "原因", "负责人"], "rationale": "explicit question aspects"}, {"fake": True}
        if stage == "coverage_check":
            self.calls[stage] += 1
            return {"assessment": "incomplete", "missing_aspects": ["原因", "负责人"], "rationale": "scripted first retrieval gap"}, {"fake": True}
        return super().complete(stage, payload)


class TwoRoundRetriever:
    def __init__(self, chunks):
        self.chunks = chunks
        self.calls = []
    def retrieve(self, workspace, meeting, chunks, question, queries, **kwargs):
        self.calls.append(deepcopy(queries))
        return ([self.chunks[0]] if len(self.calls) == 1 else self.chunks[1:]), {"scripted": True}


def line_chunks(meeting):
    chunks = []
    pos = 0
    for index, line in enumerate(meeting["transcript"].splitlines(keepends=True)):
        chunks.append(Chunk(chunk_id=f"line_{index}", meeting_id=meeting["meeting_id"], workspace_id="local",
            source_revision=meeting["source_revision"], ordinal=index, text=line,
            char_start=pos, char_end=pos+len(line), line_start=index+1, line_end=index+1))
        pos += len(line)
    return chunks


def test_aspect_gaps_get_one_supplement_before_draft_and_review(tmp_path):
    """AT-002 AT-011 L2: FX01 missing owner/reason enters actual model inputs once."""
    store, meeting, model, flow = setup_flow(tmp_path, "FX01", model=GapModel())
    chunks = line_chunks(meeting)
    flow.retriever = TwoRoundRetriever([chunks[2], chunks[3], chunks[4]])
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question=FIXTURES["FX01"]["queries"][0], task_type="aspect_qa"))
        assert run["status"] == "completed", run
        assert run["result"]["plan"]["aspects"] == ["最终决定", "原因", "负责人"]
        assert len(flow.retriever.calls) == 2
        assert run["result"]["budget"]["supplemental_retrievals"]["used"] == 1
        for stage in ("draft", "review"):
            payload = next(payload for name, payload in model.payloads if name == stage)
            text = "".join(item["text"] for item in payload["evidence"])
            assert "回归测试需要更多时间" in text and "小陈负责正式上线" in text
        assert len([e for e in store.list_events("local", run["run_id"]) if e["event"] == "retrieval.supplemented"]) == 1
    finally:
        flow.close()


def test_total_budget_counts_internal_attempts_before_requests(tmp_path):
    """AT-013 L2: different protocol/transport attempts share a persisted cap."""
    class RetryingModel(ScriptedModel):
        def complete(self, stage, payload):
            for attempt in range(1, 8):
                _before_attempt(stage, attempt, {"schema_retries": int(attempt > 1), "transport_retries": attempt // 2})
                self.calls["actual_requests"] += 1
            return super().complete(stage, payload)
    store, meeting, model, flow = setup_flow(tmp_path, "FX01", model=RetryingModel(), max_model_calls=3)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="最终方案"))
        assert run["status"] == "budget_exhausted", run
        assert model.calls["actual_requests"] == 3
        budget = store.get_refactor_run("local", run["run_id"])["budget"]
        assert budget["model_calls"] == {"limit": 3, "used": 3}
        assert flow.retry("local", run["run_id"])["status"] == "budget_exhausted"
        assert model.calls["actual_requests"] == 3
    finally:
        flow.close()


def grounded_actions(payload, title="整理测试记录", owner="小王"):
    units = payload.get("evidence_units") or build_evidence_units(payload["evidence"], max_unit_chars=400)
    unit = next(unit for unit in units if title in unit["quote"] and owner in unit["quote"])
    return resolve_model_draft({"actions": [{"title": title, "owner": owner, "evidence_ids": [unit["unit_id"]],
        "field_support": {field: {"supporting_evidence_ids": [unit["unit_id"]]} for field in ("title", "owner")}}]}, units)


def test_targeted_action_scope_excludes_other_topics(tmp_path):
    """AT-004 L2: FX02 explicit scope routes to restricted action draft."""
    class TargetModel(ScriptedModel):
        def complete(self, stage, payload):
            if stage == "draft":
                self.calls[stage] += 1
                assert "只整理测试记录" in payload["question"]
                return grounded_actions(payload), {"fake": True}
            return super().complete(stage, payload)
    store, meeting, model, flow = setup_flow(tmp_path, "FX02", model=TargetModel())
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="只整理测试记录行动", mode="actions", scope="targeted"))
        assert run["status"] == "awaiting_approval", run
        assert run["result"]["task_type"] == "targeted_actions"
        assert [item["title"] for item in store.get_proposal("local", run["run_id"])["actions"]] == ["整理测试记录"]
        assert model.calls["extract_window"] == 0
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_validate_and_review_share_one_content_repair(tmp_path):
    """AT-012 L2: FX02 a fixed owner after validation cannot buy another review repair."""
    class TwoErrors(ScriptedModel):
        def complete(self, stage, payload):
            if stage == "draft":
                self.calls[stage] += 1
                output = grounded_actions(payload)
                if self.calls[stage] == 1:
                    output["actions"][0]["owner"] = "未获证据支持的负责人"
                return output, {"fake": True}
            if stage == "review_batch":
                self.calls[stage] += 1
                return {"assessment": "incomplete", "missing_aspects": [], "rationale": "scripted unresolved semantics",
                        "issues": [{"code": "contradiction", "detail": "需核对确认状态", "error_type": "content_error",
                                    "item_id": payload["draft"]["actions"][0]["item_id"],
                                    "field_path": "semantic_status", "suggested_action": "repair"}]}, {"fake": True}
            return super().complete(stage, payload)
    store, meeting, model, flow = setup_flow(tmp_path, "FX02", model=TwoErrors())
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="只整理测试记录", mode="actions", task_type="targeted_actions"))
        assert run["status"] == "needs_review", run
        assert model.calls["draft"] == 2 and model.calls["review_batch"] == 1
        assert run["result"]["repair_count"] == 1
        assert run["result"]["budget"]["content_repairs"]["used"] == 1
        assert store.get_proposal("local", run["run_id"]) is None
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_unresolved_gaps_stop_after_one_supplement_with_partial_answer(tmp_path):
    """AT-010 AT-011 L2: FX04 partial cited answer explicitly preserves uncertainty."""
    class PartialModel(GapModel):
        def complete(self, stage, payload):
            if stage == "draft":
                self.calls[stage] += 1
                units = build_evidence_units(payload["evidence"], max_unit_chars=400)
                unit = next(u for u in units if "没有最终决定" in u["quote"])
                return resolve_model_draft({"answer": [{"text": "当前证据未明确最终决定，双方理由仍需补充。", "evidence_ids": [unit["unit_id"]],
                    "field_support": {"text": {"supporting_evidence_ids": [unit["unit_id"]]}}}],
                    "uncertainties": ["当前证据没有足够的负责人或日期信息，需补充确认。"]}, units), {"fake": True}
            if stage == "review":
                self.calls[stage] += 1
                return {"assessment": "insufficient", "missing_aspects": ["负责人"], "rationale": "source does not resolve owner"}, {"fake": True}
            return super().complete(stage, payload)
    store, meeting, model, flow = setup_flow(tmp_path, "FX04", model=PartialModel())
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="最终决定与负责人是什么", task_type="aspect_qa"))
        assert run["status"] == "needs_review", run
        assert run["result"]["budget"]["supplemental_retrievals"]["used"] == 1
        answer = run["result"]["draft"]["answer"][0]["text"]
        assert "当前证据未明确" in answer and "从未" not in answer
        assert run["result"]["draft"]["uncertainties"]
        assert model.calls["draft"] == 1 and model.calls["review"] == 1
        assert flow.retry("local", run["run_id"])["status"] == "needs_review"
        assert store.list_tasks("local") == []
    finally:
        flow.close()


def test_cross_window_cancellation_has_direct_source_and_relations(tmp_path):
    """AT-009 AT-018 L2: FX01 later direct cancellation beats an earlier proposal/question."""
    class RelationModel(ScriptedModel):
        def complete(self, stage, payload):
            if stage == "extract_window":
                self.calls[stage] += 1
                self.payloads.append((stage, deepcopy(payload)))
                actions = []
                for unit in payload["evidence_units"]:
                    quote = unit["quote"]
                    if "建议小李制作一份现场宣传单" in quote:
                        actions.append({"item_id": "flyer", "title": "制作一份现场宣传单", "owner": "小李", "semantic_status": "proposed", "evidence_ids": [unit["unit_id"]]})
                    if "这个建议取消" in quote:
                        prior = [item["item_id"] for item in payload["previous_candidates"] if item["title"] == "制作一份现场宣传单"]
                        actions.append({"item_id": "cancel_flyer", "title": "现场宣传单", "owner": None, "semantic_status": "cancelled", "related_item_ids": prior or ["flyer"], "relation_type": "cancels", "evidence_ids": [unit["unit_id"]]})
                    if "确认，小陈负责正式上线" in quote:
                        actions.append({"item_id": "release", "title": "正式上线", "owner": "小陈", "evidence_ids": [unit["unit_id"]],
                            "field_support": {field: {"supporting_evidence_ids": [unit["unit_id"]]} for field in ("title", "owner")}})
                return resolve_model_draft({"actions": actions}, payload["evidence_units"]), {"fake": True}
            if stage == "reconcile_actions":
                self.calls[stage] += 1
                self.payloads.append((stage, deepcopy(payload)))
                items = deepcopy(payload["candidates"])
                if any(item["item_id"] == "cancel_flyer" for item in items):
                    text = "".join(e["text"] for e in payload["evidence"])
                    assert "建议小李制作一份现场宣传单" in text and "这个建议取消" in text
                    for item in items:
                        if item["item_id"] == "flyer":
                            item["semantic_status"] = "cancelled"
                            item["related_item_ids"] = ["cancel_flyer"]
                return {"actions": items}, {"fake": True}
            return super().complete(stage, payload)
    store, meeting, model, flow = setup_flow(tmp_path, "FX01", model=RelationModel(), scan_window_chars=75, scan_overlap_chars=20)
    try:
        run = flow.start("local", full_request(meeting))
        assert run["status"] == "awaiting_approval", run
        assert {a["title"] for a in store.get_proposal("local", run["run_id"])["actions"]} == {"正式上线"}
        records = store.get_scan_windows("local", run["run_id"])
        all_candidates = [a for window in records for a in window["result"]["actions"]]
        assert any(a["item_id"] == "cancel_flyer" and a["related_item_ids"] == ["flyer"] for a in all_candidates)
        assert model.calls["extract_window"] > 1
        assert store.list_tasks("local") == []
    finally:
        flow.close()


@pytest.mark.parametrize("output,expected", [({"actions": []}, "completed"), ({}, "failed"), ("", "failed"), ("{broken", "failed")])
def test_only_explicit_parsed_empty_actions_count_as_success(tmp_path, output, expected):
    """AT-007 L2: empty success is distinct from absent, empty, or malformed responses."""
    class EmptyModel(ScriptedModel):
        def complete(self, stage, payload):
            if stage == "extract_window":
                return deepcopy(output), {"fake": True}
            return super().complete(stage, payload)
    store, meeting, _, flow = setup_flow(tmp_path, "FX02", model=EmptyModel())
    try:
        run = flow.start("local", full_request(meeting))
        assert run["status"] == expected
        windows = store.get_scan_windows("local", run["run_id"])
        if expected == "completed":
            assert all(window["status"] == "extracted" and window["result"]["actions"] == [] for window in windows)
            assert run["result"]["coverage"]["coverage_ratio"] == 1
        else:
            assert windows[0]["status"] == "failed" and windows[0]["error"]
            assert run["result"]["coverage"]["coverage_ratio"] == 0
        assert store.get_proposal("local", run["run_id"]) is None
    finally:
        flow.close()


@pytest.mark.parametrize("option,limit,dimension", [("max_input_chars", 1, "input_chars"),
    ("max_output_chars", 63999, "output_chars"), ("max_processing_seconds", 59, "processing_seconds")])
def test_multidimensional_reservation_is_atomic_and_persistent(tmp_path, option, limit, dimension):
    """AT-013 L2: input/output character and processing-time reservations stop before calls."""
    store, meeting, model, flow = setup_flow(tmp_path, "FX01", **{option: limit})
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="最终决定是什么"))
        assert run["status"] == "budget_exhausted", run
        assert sum(model.calls.values()) == 0
        budget = store.get_refactor_run("local", run["run_id"])["budget"]
        assert budget[dimension]["limit"] == limit
        # The transaction cannot consume earlier dimensions when a later one fails.
        assert all(budget[key]["used"] == 0 for key in ("model_calls", "input_chars", "output_chars", "processing_seconds"))
        assert flow.retry("local", run["run_id"])["status"] == "budget_exhausted"
    finally:
        flow.close()


def test_unbounded_network_wrappers_are_rejected_on_strict_path(tmp_path):
    """AT-013 L2: the opt-in path does not claim bounds for opaque SDK sessions."""
    class OpaqueCodex(ScriptedModel):
        provider_name = "openai-codex"
    store, meeting, model, flow = setup_flow(tmp_path, "FX01", model=OpaqueCodex())
    try:
        from meeting_agent.storage import Conflict
        with pytest.raises(Conflict) as error:
            flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="最终决定是什么"))
        assert error.value.code == "provider_budget_unsupported"
        assert not model.calls
    finally:
        flow.close()


def test_review_keeps_opposing_source_after_bad_reconciliation(tmp_path):
    """AT-009 L2: bad reconciliation cannot hide the late cancellation from review."""
    class BadReconciliation(ScriptedModel):
        def complete(self, stage, payload):
            if stage == "review_batch" and payload.get("coverage_window"):
                # This test targets the cancellation-bearing action batch;
                # separate empty-window omission reviews have no draft item.
                return FakeModel.complete(self, stage, payload)
            if stage == "extract_window":
                actions = []
                for unit in payload["evidence_units"]:
                    if "建议小李制作一份现场宣传单" in unit["quote"]:
                        actions.append({"item_id": "flyer", "title": "制作一份现场宣传单", "owner": "小李",
                            "evidence_ids": [unit["unit_id"]], "field_support": {
                                field: {"supporting_evidence_ids": [unit["unit_id"]]} for field in ("title", "owner")}})
                    if "这个建议取消" in unit["quote"]:
                        actions.append({"item_id": "cancel", "title": "现场宣传单", "semantic_status": "cancelled",
                            "related_item_ids": ["flyer"], "relation_type": "cancels", "evidence_ids": [unit["unit_id"]]})
                return resolve_model_draft({"actions": actions}, payload["evidence_units"]), {"fake": True}
            if stage == "review_batch":
                self.calls[stage] += 1
                assert any("这个建议取消" in item["text"] for item in payload["evidence"])
                return {"assessment": "incomplete", "missing_aspects": [], "rationale": "direct source cancels this suggestion",
                        "issues": [{"code": "cancelled_action", "detail": "source cancellation must be applied",
                                    "item_id": payload["draft"]["actions"][0]["item_id"], "field_path": "semantic_status",
                                    "error_type": "contradiction", "suggested_action": "repair"}]}, {"fake": True}
            return super().complete(stage, payload)
    store, meeting, model, flow = setup_flow(tmp_path, "FX01", model=BadReconciliation(), scan_window_chars=75, scan_overlap_chars=20)
    try:
        run = flow.start("local", full_request(meeting))
        assert run["status"] == "needs_review", run
        assert model.calls["review_batch"] == 2
        assert store.get_proposal("local", run["run_id"]) is None
    finally:
        flow.close()


def test_supplement_repacking_retains_gaps_and_original_answer_within_frozen_budget(tmp_path):
    """AT-002 AT-011 L2: two near-6000-character rounds share one 6000-character model context."""
    source_lines = FIXTURES["FX01"]["source_text"].splitlines(keepends=True)
    first = "背景。" * 1900 + "\n" + source_lines[2]
    second = "背景。" * 1900 + "\n" + source_lines[3] + source_lines[4]
    assert 5600 < len(first) < 6000 and 5600 < len(second) < 6000
    store = Store(tmp_path / "business.sqlite")
    meeting = store.create_meeting("local", MeetingInput(title="FX01 bounded supplemental context",
        transcript=first + second, meeting_date="2026-10-07", meeting_timezone="Asia/Tokyo"))
    chunks = [Chunk(chunk_id=f"round_{index}", meeting_id=meeting["meeting_id"], ordinal=index,
        text=body, char_start=start, char_end=start+len(body),
        line_start=(first+second)[:start].count("\n")+1,
        line_end=(first+second)[:start+len(body)-1].count("\n")+1)
        for index, (start, body) in enumerate(((0, first), (len(first), second)))]

    class BoundedAnswer(GapModel):
        def complete(self, stage, payload):
            if stage == "draft":
                self.calls[stage] += 1
                self.payloads.append((stage, deepcopy(payload)))
                units = build_evidence_units(payload["evidence"], max_unit_chars=400)
                selected = [unit for unit in units if any(text in unit["quote"] for text in (
                    "确定下周二正式上线", "确认，小陈负责正式上线"))]
                assert len(selected) >= 2
                return resolve_model_draft({"answer": [{"text": unit["quote"].strip(),
                    "evidence_ids": [unit["unit_id"]], "field_support": {"text": {
                        "supporting_evidence_ids": [unit["unit_id"]]}}} for unit in selected]}, units), {"fake": True}
            return super().complete(stage, payload)

    model = BoundedAnswer()
    retriever = TwoRoundRetriever(chunks)
    flow = Workflow(store, model, tmp_path / "checkpoints.sqlite", refactor_enabled=True, retriever=retriever,
                    max_context_chars=6000)
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question=FIXTURES["FX01"]["queries"][0], task_type="aspect_qa"))
        assert run["status"] == "completed", run
        for stage in ("draft", "review"):
            payload = next(payload for name, payload in model.payloads if name == stage)
            assert sum(len(item["text"]) for item in payload["evidence"]) <= 6000
            source = "".join(item["text"] for item in payload["evidence"])
            assert "确定下周二正式上线" in source and "回归测试需要更多时间" in source and "小陈负责正式上线" in source
        answer = "".join(item["text"] for item in run["result"]["draft"]["answer"])
        assert "确定下周二正式上线" in answer and "回归测试需要更多时间" in answer
        events = store.list_events("local", run["run_id"])
        trim = next(event["data"] for event in events if event["event"] == "retrieval.repacked")
        assert trim["offered_chars"] == len(first) + len(second) and trim["context_chars"] <= 6000
        assert sum(item["dropped_chars"] for item in trim["trimming"]) > 0
        assert {item["origin"] for item in trim["trimming"]} == {"initial", "supplemental"}
        assert run["result"]["budget"]["supplemental_retrievals"]["used"] == 1
    finally:
        flow.close()


def test_single_aspect_avoids_fixed_coverage_call_but_retains_review(tmp_path):
    """AT-001 L2: simple strict QA keeps mandatory review without an unconditional extra model call."""
    store, meeting, model, flow = setup_flow(tmp_path, "FX01")
    try:
        run = flow.start("local", RunRequest(meeting_id=meeting["meeting_id"], question="最终上线方案是什么", task_type="targeted_qa"))
        assert run["status"] == "completed", run
        assert model.calls["coverage_check"] == 0
        assert model.calls["draft"] == model.calls["review"] == 1
        assert run["result"]["budget"]["model_calls"]["used"] == 3
    finally:
        flow.close()
