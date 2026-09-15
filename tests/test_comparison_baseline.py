"""Historical comparison must never rewrite output or imply a new model run."""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path

import pytest

from meeting_agent.evaluation_review import canonical_sha256, export_review, summarize_report

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "prepare_comparison_baseline", ROOT / "scripts/prepare_comparison_baseline.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


@pytest.fixture
def historical_inputs():
    text = "Manager: Publish the minutes."
    expected = {"type": "answer", "required_facts": ["Publish the minutes and mention Manager."],
                "gold_quotes": [text], "forbidden_assertions": []}
    case = {"case_id": "case-1", "meeting_id": "meeting-1", "mode": "qa",
            "question": "What should be published?", "expected": expected, "split": "dev"}
    meeting = {"meeting_id": "meeting-1", "title": "Planning", "meeting_date": None,
               "transcript": text, "source": {"transcript_sha256": builder.sha256(text)}}
    original = {"dataset_id": "original", "cases": [case], "meetings": [meeting]}
    config = {"retrieval_modes": ["bm25", "dense", "hybrid"], "fake": False,
              "provider": "fixture-no-network", "model": "historical-model"}
    row = {
        "evaluation_id": "eval-1", "run_id": "historical-run-1", "case_id": "case-1",
        "source_meeting_id": "meeting-1", "group_id": "group-1", "split": "dev",
        "retrieval_mode": "bm25", "actual_retrieval_mode": "bm25", "fallback": False,
        "repetition": 1, "expected_type": "answer", "question": case["question"],
        "mode": "qa", "expected": deepcopy(expected), "status": "completed", "latency_ms": 123,
        "result": {
            "draft": {"answer": [{"text": "Publish the minutes.",
                "citations": [{"chunk_id": "chunk-1", "quote": text}]}],
                "actions": [], "uncertainties": [], "insufficient_evidence": False},
            "evidence": [{"chunk_id": "chunk-1", "meeting_id": "meeting-1", "ordinal": 0,
                          "text": text, "line_start": 1, "line_end": 1,
                          "char_start": 0, "char_end": len(text)}],
            "usage": [{"provider": "historical", "input_tokens": 42,
                       "output_tokens": 7, "unknown_usage": False}],
        },
        "events": [{"event_type": "historical_event", "payload": {"unchanged": True}}],
        "audit": {"automatic_passed": True, "checks": {"no_execution_before_approval": True}},
    }
    plan = {key: row[key] for key in ["evaluation_id", "case_id", "source_meeting_id",
                                    "group_id", "split", "retrieval_mode", "repetition", "expected_type"]}
    parent = {
        "schema_version": 2, "kind": "agent_end_to_end_evaluation", "dataset_id": "original",
        "dataset_sha256": builder.sha256(encode(original)), "configuration": config,
        "config_sha256": canonical_sha256(config), "source_sha256": {"provider.py": "old-hash"},
        "planned_runs": 1, "planned_evaluations": [plan], "cases": [row],
        "created_at": "2026-09-14T01:00:00+00:00", "finished_at": "2026-09-14T01:01:00+00:00",
        "sessions": [{"started_at": "2026-09-14T01:00:00+00:00"}], "limitations": [],
    }
    calibrated = deepcopy(original)
    calibrated.update({"dataset_id": "calibrated", "human_verified": False,
                       "independent_test": False,
                       "calibration": {"source_dataset_sha256": parent["dataset_sha256"]}})
    calibrated["cases"][0].update({
        "benchmark_split": "regression",
        "calibration": {"original_question_sha256": builder.sha256(case["question"])},
        "expected": {**expected, "required_facts": ["Publish the minutes."],
                     "optional_context": ["The manager's identity."], "response_kind": "answer"},
    })
    return parent, original, calibrated


def test_preserved_generation_is_rescored_without_inventing_a_new_run(historical_inputs, tmp_path):
    parent, original, calibrated = historical_inputs
    before = deepcopy(historical_inputs)
    result = builder.build_historical_baseline(*map(encode, historical_inputs), derived_at="frozen")
    assert historical_inputs == before
    old, new = parent["cases"][0], result["cases"][0]
    for key in ["result", "events", "run_id", "evaluation_id", "latency_ms", "status"]:
        assert new[key] == old[key]
    assert "response" not in new["result"]
    assert new["original_expected"] == old["expected"]
    assert new["original_audit"] == old["audit"]
    assert new["original_split"] == "dev" and new["split"] == "regression"
    assert new["audit"]["rubric"] == ["Publish the minutes."]
    assert new["audit"]["automatic_passed"] is True
    assert result["configuration"] == parent["configuration"]
    assert result["source_sha256"] == parent["source_sha256"]
    assert result["provenance"]["generation_calls_for_this_artifact"] == 0
    assert result["provenance"]["historical_rescore_only"] is True
    assert result["dataset_sha256"] == builder.sha256(encode(calibrated))
    assert result["sessions"] == []
    summary = summarize_report(result)
    assert summary["overall"]["usage"]["observed_input_tokens"] == 42
    assert summary["overall"]["semantic"]["agent"]["reviewed_runs"] == 0
    packet = export_review(result, tmp_path / "review")
    assert packet["report_sha256"] == canonical_sha256(result)
    assert len((tmp_path / "review/blind/samples.jsonl").read_text().splitlines()) == 1


@pytest.mark.parametrize("mutation,error", [
    ("question", "question/meeting/mode"),
    ("transcript", "meeting input"),
    ("date", "meeting input"),
    ("transcript_hash", "transcript hash"),
    ("question_hash", "question hash"),
    ("source_dataset_hash", "bound to the original dataset"),
    ("historical_expected", "original BM25 input"),
    ("fallback", "original BM25 input"),
    ("no_execution_unknown", "no-execution observation"),
])
def test_mismatched_or_unknown_inputs_refuse_same_input_comparison(historical_inputs, mutation, error):
    parent, original, calibrated = historical_inputs
    if mutation == "question":
        calibrated["cases"][0]["question"] = "A rewritten question"
    elif mutation == "transcript":
        calibrated["meetings"][0]["transcript"] += " altered"
    elif mutation == "date":
        calibrated["meetings"][0]["meeting_date"] = "2026-09-15"
    elif mutation == "transcript_hash":
        calibrated["meetings"][0]["source"]["transcript_sha256"] = "stale"
    elif mutation == "question_hash":
        calibrated["cases"][0]["calibration"]["original_question_sha256"] = "stale"
    elif mutation == "source_dataset_hash":
        parent["dataset_sha256"] = "stale"
    elif mutation == "historical_expected":
        parent["cases"][0]["expected"]["required_facts"] = ["Tampered rubric"]
    elif mutation == "fallback":
        parent["cases"][0]["fallback"] = True
    elif mutation == "no_execution_unknown":
        parent["cases"][0]["audit"]["checks"].pop("no_execution_before_approval")
    with pytest.raises(ValueError, match=error):
        builder.build_historical_baseline(*map(encode, historical_inputs))


def test_local_twelve_outputs_are_exact_historical_outputs():
    target = builder.LOCAL / "r0-calibrated-bm25-12.json"
    if not target.exists():
        pytest.skip("Historical public-transcript evaluation artifacts remain local")
    result = json.loads(target.read_text())
    parent = json.loads((builder.LOCAL / "agent-quality-v1-e2e-20260914.json").read_text())
    originals = {row["evaluation_id"]: row for row in parent["cases"]}
    assert result["planned_runs"] == 12 == len(result["cases"])
    for row in result["cases"]:
        old = originals[row["evaluation_id"]]
        assert row["result"] == old["result"] and row["events"] == old["events"]
        assert row["original_audit"] == old["audit"]
        assert row["retrieval_mode"] == "bm25"
    assert summarize_report(result)["overall"]["automatic"]["passed"] == 11
