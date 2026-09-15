import hashlib
import json
from pathlib import Path

import pytest

from meeting_agent.evaluation_archive import archive_evaluation
from meeting_agent.evaluation_review import canonical_sha256, output_fingerprint


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False))
    return path


@pytest.fixture
def inputs(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "workflow.py").write_text("def run():\n    return 'frozen'\n")
    (source / ".env").write_text("SECRET_KEY=never-copy-me")
    dataset = write_json(tmp_path / "dataset.json", {"dataset_id": "fixture",
                         "meetings": [{"transcript": "PRIVATE original meeting text"}]})
    configuration = {"fake": True, "provider_endpoint": "https://private-provider.invalid"}
    plan = {"evaluation_id": "eval-1", "case_id": "case-1", "source_meeting_id": "meeting-1",
            "group_id": "group-1", "split": "regression", "retrieval_mode": "bm25",
            "repetition": 1, "expected_type": "answer"}
    row = {**plan, "actual_retrieval_mode": "bm25", "fallback": False,
           "question": "PRIVATE question", "mode": "qa", "status": "completed",
           "expected": {"type": "answer", "required_facts": ["PRIVATE fact"]},
           "result": {"draft": {"answer": [{"text": "PRIVATE answer", "citations": [
               {"chunk_id": "chunk-1", "quote": "PRIVATE quote"}]}], "actions": [],
               "uncertainties": [], "insufficient_evidence": False},
               "evidence": [{"chunk_id": "chunk-1", "text": "PRIVATE quote"}],
               "retrieval_diagnostics": {"requested_mode": "bm25", "actual_mode": "bm25",
                                         "fallback": False}},
           "audit": {"automatic_passed": True, "validation_errors": [], "checks": {
               "no_execution_before_approval": True, "run_did_not_fail": True,
               "answer_returned": True, "grounding_contract_valid": True, "qa_has_no_actions": True}}}
    report = {"schema_version": 2, "kind": "agent_end_to_end_evaluation", "dataset_id": "fixture",
              "dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
              "configuration": configuration, "config_sha256": canonical_sha256(configuration),
              "source_sha256": {"workflow.py": hashlib.sha256((source / "workflow.py").read_bytes()).hexdigest()},
              "planned_runs": 1, "planned_evaluations": [plan], "cases": [row], "complete": True}
    report_path = write_json(tmp_path / "report.json", report)
    kwargs = {"round_id": "r0", "change_note": "Freeze initial baseline",
              "archive_root": tmp_path / "private", "summary_root": tmp_path / "public",
              "source_snapshot": source}
    return report_path, dataset, kwargs


def annotation(report, *, overall="partial"):
    row = report["cases"][0]
    return {"schema_version": 1, "review_id": "review-1", "report_sha256": canonical_sha256(report),
            "output_fingerprint": output_fingerprint(row), "reviewer_type": "agent",
            "reviewer_id": "reviewer-1", "evaluation_id": row["evaluation_id"],
            "source_reviewer_type": "agent", "facts": [{"fact_index": 0, "covered": overall == "full",
                "reason": "PRIVATE fact review"}],
            "claims": [{"claim_index": 0, "correct": True, "grounded": True, "reason": "PRIVATE judgment"}],
            "citations": [{"item_type": "answer", "item_index": 0, "citation_index": 0,
                           "entails": True, "reason": "PRIVATE citation judgment"}],
            "action_matches": [], "status_appropriate": True, "response_is_abstention": False,
            "overall": overall, "reason": "PRIVATE review explanation"}


def test_freezes_private_evidence_and_only_publishes_summary(inputs):
    report, dataset, kwargs = inputs
    result = archive_evaluation(report, dataset, **kwargs)
    private = Path(result["archive_dir"])
    manifest = json.loads(Path(result["manifest_path"]).read_text())
    assert (private / "report.json").read_bytes() == report.read_bytes()
    assert (private / "dataset.json").read_bytes() == dataset.read_bytes()
    assert (private / "source/workflow.py").exists()
    assert not list(private.rglob(".env"))
    assert manifest["source_snapshot_status"] == "verified"
    assert manifest["evaluation_mode"] == "fake_workflow_only"
    public = "\n".join(p.read_text() for p in kwargs["summary_root"].rglob("*") if p.is_file())
    assert "PRIVATE" not in public
    assert "private-provider" not in public
    assert "never-copy-me" not in public
    assert result["review_status"] == "review_incomplete"


def test_identical_input_is_idempotent_and_review_appends_without_changing_baseline(inputs, tmp_path):
    report, dataset, kwargs = inputs
    first = archive_evaluation(report, dataset, **kwargs)
    frozen = Path(first["manifest_path"]).read_bytes()
    again = archive_evaluation(report, dataset, **kwargs)
    assert again["created"] is False
    assert again["revision_id"] == "0001"
    annotations = write_json(tmp_path / "annotations.json", [annotation(json.loads(report.read_text()))])
    second = archive_evaluation(report, dataset, annotations_path=annotations, **kwargs)
    assert second["revision_id"] == "0002"
    assert Path(first["manifest_path"]).read_bytes() == frozen
    manifest = json.loads(Path(second["manifest_path"]).read_text())
    assert manifest["review_status"] == "agent_review_complete"
    assert manifest["metrics"]["overall"]["semantic"]["human"]["reviewed_runs"] == 0
    assert "missing_required_facts" in manifest["failure_cases"][0]["categories"]
    # Retrying the old attempt never moves the latest pointer backwards.
    archive_evaluation(report, dataset, **kwargs)
    latest = json.loads((kwargs["summary_root"] / "r0/latest.json").read_text())
    assert latest["revision_id"] == "0002"


def test_partial_failed_and_resumed_attempts_preserve_denominator(inputs):
    report_path, dataset, kwargs = inputs
    report = json.loads(report_path.read_text())
    row = report["cases"][0]
    report.update(cases=[], complete=False, stop_reason="plan_only")
    write_json(report_path, report)
    planned = archive_evaluation(report_path, dataset, **kwargs)
    assert planned["status"] == "planned"
    report.pop("stop_reason")
    write_json(report_path, report)
    partial = archive_evaluation(report_path, dataset, **kwargs)
    assert partial["status"] == "partial"
    failed = archive_evaluation(report_path, dataset, failure_reason="PRIVATE provider outage", **kwargs)
    assert failed["status"] == "failed"
    manifest = json.loads(Path(failed["manifest_path"]).read_text())
    assert manifest["metrics"]["overall"]["planned_runs"] == 1
    assert manifest["failure_cases"][0]["categories"] == ["unrun"]
    report.update(cases=[row], complete=True)
    write_json(report_path, report)
    finished = archive_evaluation(report_path, dataset, **kwargs)
    assert finished["status"] == "completed"
    assert finished["revision_id"] == "0004"


@pytest.mark.parametrize("round_id", ["../outside", "/absolute", ".", "x/y", "x\\y", ".hidden"])
def test_rejects_round_traversal(inputs, round_id):
    report, dataset, kwargs = inputs
    kwargs["round_id"] = round_id
    with pytest.raises(ValueError, match="round_id"):
        archive_evaluation(report, dataset, **kwargs)


@pytest.mark.parametrize("name", ["../workflow.py", ".env", "/etc/password.py", "x/../../workflow.py"])
def test_rejects_unsafe_source_allowlist(inputs, name):
    report, dataset, kwargs = inputs
    with pytest.raises(ValueError, match="allowlisted"):
        archive_evaluation(report, dataset, source_files=[name], **kwargs)


def test_rejects_wrong_dataset_source_or_configuration(inputs):
    report_path, dataset, kwargs = inputs
    dataset.write_text(dataset.read_text() + "\n")
    with pytest.raises(ValueError, match="Dataset SHA256"):
        archive_evaluation(report_path, dataset, **kwargs)
    dataset.write_text(dataset.read_text()[:-1])
    (kwargs["source_snapshot"] / "workflow.py").write_text("modified\n")
    with pytest.raises(ValueError, match="does not match evaluated source"):
        archive_evaluation(report_path, dataset, **kwargs)
    kwargs["source_snapshot"] = None
    report = json.loads(report_path.read_text())
    report["configuration"]["fake"] = False
    write_json(report_path, report)
    with pytest.raises(ValueError, match="Configuration SHA256"):
        archive_evaluation(report_path, dataset, **kwargs)


def test_changed_experiment_requires_new_round(inputs):
    report_path, dataset, kwargs = inputs
    archive_evaluation(report_path, dataset, **kwargs)
    report = json.loads(report_path.read_text())
    report["configuration"]["model"] = "different-model"
    report["config_sha256"] = canonical_sha256(report["configuration"])
    write_json(report_path, report)
    with pytest.raises(ValueError, match="new round_id"):
        archive_evaluation(report_path, dataset, **kwargs)


def test_supplied_summary_cannot_forge_human_review(inputs, tmp_path):
    report, dataset, kwargs = inputs
    supplied = write_json(tmp_path / "summary.json", {"human_review_complete": True, "PRIVATE": "text"})
    result = archive_evaluation(report, dataset, review_summary_path=supplied, **kwargs)
    assert result["review_status"] == "review_incomplete"
    assert "PRIVATE" not in Path(result["manifest_path"]).read_text()


def test_rejects_stale_annotation_and_falsely_completed_report(inputs, tmp_path):
    report_path, dataset, kwargs = inputs
    report = json.loads(report_path.read_text())
    review = annotation(report)
    review["report_sha256"] = "0" * 64
    reviews = write_json(tmp_path / "reviews.json", [review])
    with pytest.raises(ValueError, match="stale"):
        archive_evaluation(report_path, dataset, annotations_path=reviews, **kwargs)
    report["cases"] = []
    write_json(report_path, report)
    with pytest.raises(ValueError, match="falsely completed"):
        archive_evaluation(report_path, dataset, **kwargs)


def test_rejects_symlink_source_and_secret_attachment(inputs, tmp_path):
    report, dataset, kwargs = inputs
    secret = tmp_path / ".env"
    secret.write_text("SECRET")
    with pytest.raises(ValueError, match="allowlisted"):
        archive_evaluation(report, dataset, attachments={"trace.json": secret}, **kwargs)
    source = kwargs["source_snapshot"] / "workflow.py"
    original = tmp_path / "outside.py"
    original.write_bytes(source.read_bytes())
    source.unlink()
    source.symlink_to(original)
    with pytest.raises(ValueError, match="escapes"):
        archive_evaluation(report, dataset, **kwargs)


def test_missing_historical_source_is_explicit(inputs):
    report, dataset, kwargs = inputs
    kwargs["source_snapshot"] = None
    result = archive_evaluation(report, dataset, **kwargs)
    manifest = json.loads(Path(result["manifest_path"]).read_text())
    assert manifest["source_snapshot_status"] == "unavailable"
    assert manifest["source_sha256"]


def test_recreates_missing_publication_from_sealed_revision(inputs):
    report, dataset, kwargs = inputs
    first = archive_evaluation(report, dataset, **kwargs)
    public = Path(first["summary_dir"])
    for file in public.iterdir():
        file.unlink()
    public.rmdir()
    recovered = archive_evaluation(report, dataset, **kwargs)
    assert recovered["created"] is False
    assert Path(recovered["summary_path"]).exists()


def test_existing_private_evidence_tampering_is_detected(inputs):
    report, dataset, kwargs = inputs
    archived = archive_evaluation(report, dataset, **kwargs)
    (Path(archived["archive_dir"]) / "report.json").write_text("{}")
    with pytest.raises(ValueError, match="integrity"):
        archive_evaluation(report, dataset, **kwargs)


def test_completed_matrix_keeps_runtime_failures_visible(inputs):
    report_path, dataset, kwargs = inputs
    report = json.loads(report_path.read_text())
    failed = {**report["cases"][0], "evaluation_id": "eval-2", "case_id": "case-2",
              "status": "failed", "audit": {"automatic_passed": False}, "result": {}}
    report["cases"].append(failed)
    report["planned_evaluations"].append({**report["planned_evaluations"][0],
                                         "evaluation_id": "eval-2", "case_id": "case-2"})
    report["planned_runs"] = 2
    write_json(report_path, report)
    result = archive_evaluation(report_path, dataset, **kwargs)
    assert result["status"] == "completed_with_failures"
    manifest = json.loads(Path(result["manifest_path"]).read_text())
    assert manifest["metrics"]["overall"]["failed_runs"] == 1
    assert "runtime_failure" in manifest["failure_cases"][1]["categories"]


def test_historical_rescore_preserves_usage_but_records_zero_new_generation(inputs):
    report_path, dataset, kwargs = inputs
    report = json.loads(report_path.read_text())
    report["configuration"]["fake"] = False
    report["config_sha256"] = canonical_sha256(report["configuration"])
    report["provenance"] = {"historical_rescore_only": True}
    report["cases"][0]["latency_ms"] = 4321
    report["cases"][0]["result"]["usage"] = [{"provider": "deepseek", "input_tokens": 123,
                                              "output_tokens": 45, "unknown_usage": False}]
    write_json(report_path, report)
    result = archive_evaluation(report_path, dataset, **kwargs)
    manifest = json.loads(Path(result["manifest_path"]).read_text())
    assert manifest["evaluation_mode"] == "historical_rescore"
    assert manifest["generation_accounting"]["new_generation_calls"] == 0
    assert manifest["generation_accounting"]["new_input_tokens"] == 0
    assert manifest["generation_accounting"]["new_output_tokens"] == 0
    assert manifest["generation_accounting"]["usage_and_latency_scope"] == "reused_historical_generation"
    assert manifest["metrics"]["overall"]["usage"]["observed_input_tokens"] == 123
    assert manifest["metrics"]["overall"]["usage"]["observed_output_tokens"] == 45
    assert manifest["metrics"]["overall"]["latency_ms"]["p50"] == 4321
    assert (Path(result["archive_dir"]) / "report.json").read_bytes() == report_path.read_bytes()
    assert "本轮新增生成调用 0 次" in Path(result["summary_path"]).read_text()


def test_ordinary_run_does_not_guess_zero_new_generation(inputs):
    report_path, dataset, kwargs = inputs
    result = archive_evaluation(report_path, dataset, **kwargs)
    manifest = json.loads(Path(result["manifest_path"]).read_text())
    assert manifest["generation_accounting"]["new_generation_calls"] is None
    assert manifest["generation_accounting"]["usage_and_latency_scope"] == "reported_evaluation_generation"
