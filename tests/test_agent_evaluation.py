"""Offline integration checks for evaluation's real workflow and retrieval wiring."""

import copy
import json
import runpy
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

import meeting_agent.agent_evaluation as evaluation_module
from meeting_agent.agent_evaluation import load_dataset, run_evaluation
from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.provider import FakeModel, ModelError
from meeting_agent.vector_index import IndexNotReady

SECRET = "private-credential-never-in-report-123456789"
LABEL_ONLY = "EXPECTED-LABEL-IS-NEVER-MODEL-CONTEXT"
TRANSCRIPT = "项目决定：完成发布验收。行动：提交验收报告；负责人：王芳；截止：2026-09-20。"


def dataset(count=2):
    return {
        "dataset_id": "offline-runner-contract-v1",
        "annotation_provenance": "test fixture, not independent semantic gold",
        "human_verified": False,
        "meetings": [{"meeting_id": "meeting-a", "group_id": "series-a",
                      "visibility": "synthetic", "split": "regression", "title": "发布验收",
                      "meeting_date": "2026-09-14", "transcript": TRANSCRIPT}],
        "cases": [{"case_id": f"case-{i:02d}", "meeting_id": "meeting-a", "mode": "qa",
                   "question": f"发布验收有什么决定？第{i}次核验。",
                   "expected": {"type": "answer", "required_facts": [LABEL_ONLY],
                                "gold_quotes": ["项目决定：完成发布验收。"]}}
                  for i in range(count)],
    }


def write_dataset(tmp_path, data=None):
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(data or dataset(), ensure_ascii=False), encoding="utf-8")
    return path


def settings(tmp_path):
    return Settings(_env_file=None, provider="fake", data_dir=tmp_path / "data",
                    api_key=SECRET, qdrant_api_key=SECRET, api_tokens={"test": SECRET})


class ObservedModel(FakeModel):
    def __init__(self, calls, *, fail=False):
        self.calls = calls
        self.fail = fail

    def complete(self, stage, payload):
        self.calls.append((stage, copy.deepcopy(payload)))
        if self.fail:
            raise ModelError("PROVIDER_TRANSIENT_ERROR", {
                "input_tokens": 11, "output_tokens": 0, "requests": 2,
                "unknown_usage": True, "transport_retries": 1, "api_key": SECRET,
            })
        value, usage = super().complete(stage, payload)
        return value, {**usage, "input_tokens": 11, "output_tokens": 7,
                       "requests": 1, "api_key": SECRET, "raw_response": SECRET}


class ObservedIndex:
    """Replace remote infrastructure; retain the production retrieval algorithm."""

    def __init__(self, *, build_failure=False, search_failure=False):
        self.builds = []
        self.searches = []
        self.build_failure = build_failure
        self.search_failure = search_failure

    def build(self, workspace, meeting_id, chunks, *, force=False):
        self.builds.append((workspace, meeting_id, [c.chunk_id for c in chunks]))
        if self.build_failure:
            raise IndexNotReady(SECRET)
        return {"status": "ready", "chunk_count": len(chunks)}

    def search(self, workspace, meeting_id, chunks, query, *, limit, exact):
        self.searches.append((workspace, meeting_id, query))
        if self.search_failure:
            raise IndexNotReady(SECRET)
        return [{"chunk_id": chunk.chunk_id, "rank": rank, "score": 1 / rank}
                for rank, chunk in enumerate(chunks[:limit], 1)]


def factories(*, fail_model=False, build_failure=False, search_failure=False):
    calls, indexes, configs = [], {}, {}

    def model_factory(config):
        return ObservedModel(calls, fail=fail_model)

    def retriever_factory(config):
        mode = config.retrieval_mode
        configs[mode] = config
        index = ObservedIndex(build_failure=build_failure, search_failure=search_failure)
        indexes[mode] = index
        return RetrievalService(config, index=index)

    return calls, indexes, configs, {"model_factory": model_factory,
                                    "retriever_factory": retriever_factory}


def evaluate(tmp_path, *, data=None, output="report.json", **kwargs):
    dataset_path = tmp_path / "dataset.json"
    if not dataset_path.exists() or data is not None:
        write_dataset(tmp_path, data)
    return run_evaluation(dataset_path, tmp_path / output, settings(tmp_path),
                          fake=True, progress=lambda _: None, **kwargs)


def test_matrix_uses_production_retriever_for_each_mode_without_gold_in_prompts(tmp_path):
    calls, indexes, configs, injected = factories()
    report = evaluate(tmp_path, modes=("bm25", "dense", "hybrid"), repetitions=2, **injected)

    assert report["complete"] and report["planned_runs"] == 12
    assert report["summary"]["automatic_passed"] == 12
    assert report["summary"]["semantic_success_rate"] is None
    assert {row["actual_retrieval_mode"] for row in report["cases"]} == {"bm25", "dense", "hybrid"}
    assert len({row["evaluation_id"] for row in report["cases"]}) == 12
    assert all(not cfg.retrieval_fallback for cfg in configs.values())
    assert indexes["bm25"].builds == indexes["bm25"].searches == []
    for mode in ("dense", "hybrid"):
        assert len(indexes[mode].builds) == 1  # One meeting, reused across cases/repetitions.
        assert indexes[mode].searches
    for row in report["cases"]:
        diag = row["result"]["retrieval_diagnostics"]
        assert diag["requested_mode"] == row["retrieval_mode"]
        assert diag["profile"] == ("existing_enhanced_bm25" if row["retrieval_mode"] == "bm25"
                                   else "controlled_common_packer")
    payloads = json.dumps(calls, ensure_ascii=False)
    assert LABEL_ONLY not in payloads and '"expected"' not in payloads
    assert '"gold_quotes"' not in payloads and '"required_facts"' not in payloads
    assert TRANSCRIPT in payloads


def test_report_preserves_usage_events_and_never_serializes_secrets(tmp_path):
    calls, _, _, injected = factories()
    report = evaluate(tmp_path, **injected)
    assert calls
    for row in report["cases"]:
        usage = row["result"]["usage"]
        assert {entry["stage"] for entry in usage} == {"plan", "draft"}
        assert sum(entry["input_tokens"] for entry in usage) == 22
        assert sum(entry["output_tokens"] for entry in usage) == 14
        events = row["events"]
        assert {event["event"] for event in events} >= {"model.usage", "retrieval.selected", "node.completed"}
        assert row["latency_ms"] >= 0
        assert row["audit"]["semantic_review_required"] is True
    assert SECRET not in (tmp_path / "report.json").read_text()
    assert report["configuration"]["provider"] == "fake"


def test_action_evaluation_stops_at_approval_without_creating_tasks(tmp_path):
    data = dataset(1)
    data["cases"][0].update(mode="actions", question="列出发布验收行动项。", expected={
        "type": "actions", "expected_actions": [{"title_any": ["提交验收报告"], "owner": "王芳",
                                                  "due_date": "2026-09-20"}],
    })
    report = evaluate(tmp_path, data=data)
    row = report["cases"][0]
    assert row["status"] == "awaiting_approval"
    assert row["result"]["proposal_hash"]
    assert row["audit"]["automatic_passed"]
    with sqlite3.connect(Path(report["runtime_dir"]) / "business.db") as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
        assert db.execute("SELECT status FROM proposals").fetchall() == [("pending",)]


def test_thirty_six_cases_can_run_in_disjoint_explicit_batches(tmp_path):
    data = dataset(36)
    first_ids = [c["case_id"] for c in data["cases"][:18]]
    second_ids = [c["case_id"] for c in data["cases"][18:]]
    first = evaluate(tmp_path, data=data, output="batch-a.json", case_ids=first_ids,
                     max_cases=18, max_runs=18)
    second = evaluate(tmp_path, output="batch-b.json", case_ids=second_ids,
                      max_cases=18, max_runs=18)
    seen_first = {row["case_id"] for row in first["cases"]}
    seen_second = {row["case_id"] for row in second["cases"]}
    assert first["complete"] and second["complete"]
    assert first["planned_runs"] + second["planned_runs"] == 36
    assert not seen_first & seen_second
    assert seen_first | seen_second == {c["case_id"] for c in data["cases"]}
    with pytest.raises(ValueError, match="bounds"):
        evaluate(tmp_path, output="too-many.json", max_cases=35)
    assert not (tmp_path / "too-many.json").exists()


def test_split_selection_excludes_other_meeting_groups(tmp_path):
    data = dataset(2)
    second_meeting = {**data["meetings"][0], "meeting_id": "meeting-b", "group_id": "series-b", "split": "test"}
    data["meetings"].append(second_meeting)
    data["cases"][1]["meeting_id"] = "meeting-b"
    report = evaluate(tmp_path, data=data, split="test")
    assert report["planned_runs"] == 1
    assert report["cases"][0]["case_id"] == "case-01"
    assert report["cases"][0]["group_id"] == "series-b"
    assert report["cases"][0]["split"] == "test"


@pytest.mark.parametrize("same_meeting", [True, False])
def test_meeting_and_related_series_may_not_cross_splits(tmp_path, same_meeting):
    data = dataset(2)
    if not same_meeting:
        data["meetings"].append({**data["meetings"][0], "meeting_id": "meeting-b"})
        data["cases"][1]["meeting_id"] = "meeting-b"
    data["cases"][1]["benchmark_split"] = "test"
    with pytest.raises(ValueError, match="leaks across"):
        load_dataset(write_dataset(tmp_path, data))


@pytest.mark.parametrize("visibility", [None, "private", "internal", "PUBLIC"])
def test_private_or_unclassified_meetings_are_rejected_before_model_calls(tmp_path, visibility):
    data = dataset(1)
    data["meetings"][0]["visibility"] = visibility
    calls, _, _, injected = factories()
    with pytest.raises(ValueError, match="public/synthetic"):
        evaluate(tmp_path, data=data, **injected)
    assert calls == [] and not (tmp_path / "report.json").exists()


@pytest.mark.parametrize("visibility", ["public", "synthetic"])
def test_explicit_public_or_synthetic_classification_is_accepted(tmp_path, visibility):
    data = dataset(1)
    data["meetings"][0]["visibility"] = visibility
    loaded, checksum = load_dataset(write_dataset(tmp_path, data))
    assert loaded["meetings"][0]["visibility"] == visibility
    assert len(checksum) == 64


@pytest.mark.parametrize("quotes", [["not in transcript"], ["。"]])
def test_gold_quote_must_map_to_one_authoritative_source_span(tmp_path, quotes):
    data = dataset(1)
    data["cases"][0]["expected"]["gold_quotes"] = quotes
    with pytest.raises(ValueError, match="uniquely"):
        load_dataset(write_dataset(tmp_path, data))


def test_completed_resume_does_not_recreate_models_or_repeat_calls(tmp_path):
    calls, _, _, injected = factories()
    first = evaluate(tmp_path, **injected)
    first_call_count = len(calls)
    resumed = evaluate(tmp_path, resume=True, **injected)
    assert resumed == first
    assert len(calls) == first_call_count
    with pytest.raises(ValueError, match="overwrite"):
        evaluate(tmp_path, **injected)


def test_resume_recovers_completed_work_after_report_write_interruption_without_new_model_calls(tmp_path, monkeypatch):
    calls, _, _, injected = factories()
    real_save = evaluation_module._save

    def interrupt_first_result(path, report):
        if report["cases"]:
            raise KeyboardInterrupt("Simulate interruption between durable workflow and report write")
        return real_save(path, report)

    monkeypatch.setattr(evaluation_module, "_save", interrupt_first_result)
    with pytest.raises(KeyboardInterrupt):
        evaluate(tmp_path, data=dataset(1), **injected)
    interrupted = json.loads((tmp_path / "report.json").read_text())
    assert interrupted["cases"] == [] and interrupted["in_progress"]
    assert len(calls) == 2
    monkeypatch.setattr(evaluation_module, "_save", real_save)

    resumed = evaluate(tmp_path, resume=True, **injected)
    assert resumed["complete"] and len(resumed["cases"]) == 1
    assert len(calls) == 2
    assert resumed["cases"][0]["status"] == "completed"


@pytest.mark.parametrize("mismatch", ["dataset", "configuration", "source", "runtime"])
def test_resume_requires_identical_frozen_inputs_even_for_complete_reports(tmp_path, mismatch):
    calls, _, _, injected = factories()
    report = evaluate(tmp_path, **injected)
    call_count = len(calls)
    options = {}
    if mismatch == "dataset":
        with (tmp_path / "dataset.json").open("a") as stream:
            stream.write("\n")
    elif mismatch == "configuration":
        options["order_seed"] = 123
    elif mismatch == "source":
        report["source_sha256"]["workflow.py"] = "older-source-fingerprint"
        (tmp_path / "report.json").write_text(json.dumps(report))
    else:
        options["runtime_dir"] = tmp_path / "different-runtime"
    with pytest.raises(ValueError, match="identical"):
        evaluate(tmp_path, resume=True, **options, **injected)
    assert len(calls) == call_count


@pytest.mark.parametrize("corruption", ["complete_without_rows", "summary", "configuration_body",
                                       "row_expected", "row_question", "row_mode", "row_plan",
                                       "schema", "planned_denominator"])
def test_resume_rejects_internally_inconsistent_saved_reports_before_model_calls(tmp_path, corruption):
    calls, _, _, injected = factories()
    report = evaluate(tmp_path, **injected)
    call_count = len(calls)
    if corruption == "complete_without_rows":
        report["cases"] = []
    elif corruption == "summary":
        report["summary"]["automatic_passed"] = 0
    elif corruption == "configuration_body":
        report["configuration"]["model"] = "another-model-with-the-old-config-hash"
    elif corruption == "row_expected":
        report["cases"][0]["expected"]["required_facts"] = ["unreviewed replacement rubric"]
    elif corruption == "row_question":
        report["cases"][0]["question"] = "This output belongs to another question."
    elif corruption == "row_mode":
        report["cases"][0]["mode"] = "actions"
    elif corruption == "row_plan":
        report["cases"][0]["case_id"] = report["cases"][1]["case_id"]
    elif corruption == "schema":
        report["schema_version"] = 1
    else:
        report["planned_runs"] = 1
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report))
    corrupted_bytes = path.read_bytes()
    with pytest.raises(ValueError):
        evaluate(tmp_path, resume=True, **injected)
    assert len(calls) == call_count
    assert path.read_bytes() == corrupted_bytes  # Reject; do not silently repair frozen evidence.


def test_concurrent_report_writer_is_rejected_without_losing_first_writer_results(tmp_path):
    write_dataset(tmp_path, dataset(1))
    entered, release = Event(), Event()
    calls = []

    class PausedModel(ObservedModel):
        def complete(self, stage, payload):
            if stage == "plan":
                entered.set()
                if not release.wait(timeout=10):
                    raise RuntimeError("test did not release evaluator")
            return super().complete(stage, payload)

    with ThreadPoolExecutor(max_workers=1) as workers:
        first = workers.submit(evaluate, tmp_path, model_factory=lambda cfg: PausedModel(calls))
        try:
            assert entered.wait(timeout=5)
            with pytest.raises(ValueError, match="already writing"):
                evaluate(tmp_path, resume=True)
        finally:
            release.set()
        report = first.result(timeout=10)
    assert report["complete"] and len(report["cases"]) == 1 and len(calls) == 2
    assert json.loads((tmp_path / "report.json").read_text()) == report
    assert evaluate(tmp_path, resume=True) == report  # Lock released after the first writer.


def test_real_plan_only_freezes_seventy_two_trials_without_constructing_network_clients(tmp_path):
    source = write_dataset(tmp_path, dataset(24))
    config = settings(tmp_path).model_copy(update={"provider": "deepseek"})
    factory_calls = []

    def forbidden_factory(cfg):
        factory_calls.append(cfg.retrieval_mode)
        raise AssertionError("Planning must not construct model or retrieval clients")

    report = run_evaluation(source, tmp_path / "planned.json", config, plan_only=True,
                            modes=("bm25", "dense", "hybrid"), max_cases=24, max_runs=72,
                            model_factory=forbidden_factory, retriever_factory=forbidden_factory,
                            progress=lambda _: None)
    assert factory_calls == []
    assert report["configuration"]["provider"] == "deepseek"
    assert report["configuration"]["fake"] is False
    assert report["planned_runs"] == len(report["planned_evaluations"]) == 72
    assert len({row["evaluation_id"] for row in report["planned_evaluations"]}) == 72
    assert report["cases"] == [] and report["complete"] is False
    assert report["stop_reason"] == "plan_only"
    assert report["summary"]["unrun_count"] == 72
    assert report["summary"]["automatic_passed"] == 0
    assert not (Path(report["runtime_dir"]) / "business.db").exists()


def test_frozen_plan_resumes_every_case_and_condition_without_existing_runtime(tmp_path):
    planned = evaluate(tmp_path, data=dataset(3), modes=("bm25", "dense", "hybrid"), plan_only=True)
    assert not Path(planned["runtime_dir"]).exists()
    calls, _, _, injected = factories()
    resumed = evaluate(tmp_path, modes=("bm25", "dense", "hybrid"), resume=True, **injected)
    assert resumed["complete"] and len(resumed["cases"]) == 9 and len(calls) == 18
    assert resumed["planned_evaluations"] == planned["planned_evaluations"]
    assert {row["evaluation_id"] for row in resumed["cases"]} == {
        row["evaluation_id"] for row in planned["planned_evaluations"]}
    assert resumed["config_sha256"] == planned["config_sha256"]
    assert resumed["summary"]["unrun_count"] == 0
    assert "stop_reason" not in resumed


def test_partial_failure_keeps_planned_denominator_and_resume_skips_recorded_failure(tmp_path):
    failed_calls, _, _, failing = factories(fail_model=True)
    first = evaluate(tmp_path, data=dataset(4), stop_after_failures=1, **failing)
    assert not first["complete"] and len(failed_calls) == 1
    assert first["summary"]["planned_runs"] == 4
    assert first["summary"]["recorded_runs"] == first["summary"]["runtime_failed"] == 1
    assert first["summary"]["unrun_count"] == 3
    assert first["summary"]["automatic_passed"] == 0
    assert first["stop_reason"] == "consecutive_runtime_failures"
    error_events = first["cases"][0]["events"]
    failed_usage = [event["data"] for event in error_events if event["event"] == "model.usage"]
    assert failed_usage[0]["unknown_usage"] is True
    assert failed_usage[0]["input_tokens"] == 11
    assert SECRET not in (tmp_path / "report.json").read_text()

    calls, _, _, succeeding = factories()
    resumed = evaluate(tmp_path, resume=True, stop_after_failures=1, **succeeding)
    assert resumed["complete"] and len(calls) == 6
    assert resumed["cases"][0] == first["cases"][0]
    assert resumed["summary"]["planned_runs"] == 4
    assert resumed["summary"]["runtime_failed"] == 1
    assert resumed["summary"]["automatic_passed"] == 3
    assert resumed["summary"]["unrun_count"] == 0
    assert len(resumed["sessions"]) == 2


def test_incomplete_resume_rejects_missing_durable_runtime(tmp_path):
    _, _, _, failing = factories(fail_model=True)
    report = evaluate(tmp_path, stop_after_failures=1, **failing)
    (Path(report["runtime_dir"]) / "business.db").unlink()
    with pytest.raises(ValueError, match="runtime is missing"):
        evaluate(tmp_path, resume=True, stop_after_failures=1)


def test_index_preparation_failure_is_recorded_without_model_call_or_error_text(tmp_path):
    calls, indexes, _, injected = factories(build_failure=True)
    report = evaluate(tmp_path, data=dataset(1), modes=("dense",), **injected)
    row = report["cases"][0]
    assert indexes["dense"].builds and calls == []
    assert row["status"] == "failed" and not row["audit"]["automatic_passed"]
    assert row["error"]["code"] == "EVALUATION_INFRASTRUCTURE_FAILED"
    assert row["error"]["error_class"] == "IndexNotReady"
    assert row["index_build"] == {"status": "error", "error_class": "IndexNotReady"}
    assert row["actual_retrieval_mode"] is None
    assert report["summary"]["runtime_failed"] == 1
    assert SECRET not in (tmp_path / "report.json").read_text()


def test_failed_index_can_only_degrade_with_explicit_opt_in_and_retains_both_diagnostics(tmp_path):
    calls, _, _, injected = factories(build_failure=True, search_failure=True)
    report = evaluate(tmp_path, data=dataset(1), modes=("dense",), allow_fallback=True, **injected)
    row = report["cases"][0]
    assert calls and row["status"] == "completed"
    assert row["index_build"] == {"status": "error", "error_class": "IndexNotReady"}
    assert row["retrieval_mode"] == "dense" and row["actual_retrieval_mode"] == "bm25"
    assert row["fallback"] is True
    assert row["result"]["retrieval_diagnostics"]["fallback_reason"] == "IndexNotReady"
    assert SECRET not in (tmp_path / "report.json").read_text()


@pytest.mark.parametrize("allow_fallback", [False, True])
def test_search_failure_is_strict_by_default_and_fallback_is_visible(tmp_path, allow_fallback):
    _, _, _, injected = factories(search_failure=True)
    report = evaluate(tmp_path, data=dataset(1), modes=("hybrid",),
                      allow_fallback=allow_fallback, **injected)
    row = report["cases"][0]
    assert report["configuration"]["retrieval_fallback"] is allow_fallback
    if allow_fallback:
        assert row["status"] == "completed" and row["fallback"] is True
        assert row["actual_retrieval_mode"] == "bm25"
        assert row["result"]["retrieval_diagnostics"]["fallback_reason"] == "IndexNotReady"
    else:
        assert row["status"] == "failed" and row["fallback"] is False
        assert not row["audit"]["automatic_passed"]
    assert SECRET not in (tmp_path / "report.json").read_text()


def test_cli_passes_explicit_matrix_selection_and_exits_on_automatic_result(tmp_path, monkeypatch):
    source = write_dataset(tmp_path, dataset(36))
    output = tmp_path / "cli-report.json"
    monkeypatch.setenv("HARNESS_PROVIDER", "fake")
    monkeypatch.setenv("AGENT_DATA_DIR", str(tmp_path / "cli-data"))
    monkeypatch.setattr(sys, "argv", ["validate_model.py", str(source), "--output", str(output),
                                     "--fake", "--modes", "bm25", "--case-id", "case-35",
                                     "--max-cases", "1", "--max-runs", "2", "--repetitions", "2",
                                     "--archive-root", str(tmp_path / "archives"),
                                     "--archive-summary-root", str(tmp_path / "summaries")])
    script = Path(__file__).parents[1] / "scripts" / "validate_model.py"
    with pytest.raises(SystemExit) as outcome:
        runpy.run_path(str(script), run_name="__main__")
    assert outcome.value.code == 0
    report = json.loads(output.read_text())
    assert report["complete"] and report["planned_runs"] == 2
    assert {row["case_id"] for row in report["cases"]} == {"case-35"}
    assert report["configuration"]["case_ids"] == ["case-35"]


def test_cli_plan_only_succeeds_with_unrun_report_without_network_factories(tmp_path, monkeypatch):
    source = write_dataset(tmp_path, dataset(24))
    output = tmp_path / "cli-plan.json"
    factory_calls = []

    def forbidden_factory(config):
        factory_calls.append(config)
        raise AssertionError("CLI plan must not instantiate network clients")

    monkeypatch.setenv("HARNESS_PROVIDER", "deepseek")
    monkeypatch.setenv("AGENT_DATA_DIR", str(tmp_path / "cli-data"))
    monkeypatch.setattr(evaluation_module, "make_model", forbidden_factory)
    monkeypatch.setattr(evaluation_module, "RetrievalService", forbidden_factory)
    monkeypatch.setattr(sys, "argv", ["validate_model.py", str(source), "--output", str(output),
                                     "--plan-only", "--modes", "bm25,dense,hybrid",
                                     "--max-cases", "24", "--max-runs", "72",
                                     "--archive-root", str(tmp_path / "archives"),
                                     "--archive-summary-root", str(tmp_path / "summaries")])
    script = Path(__file__).parents[1] / "scripts" / "validate_model.py"
    with pytest.raises(SystemExit) as outcome:
        runpy.run_path(str(script), run_name="__main__")
    assert outcome.value.code == 0 and factory_calls == []
    report = json.loads(output.read_text())
    assert report["stop_reason"] == "plan_only" and report["complete"] is False
    assert report["cases"] == [] and report["summary"]["unrun_count"] == 72
