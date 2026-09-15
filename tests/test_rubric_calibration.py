"""Fail closed if calibration changes the compared question or source evidence."""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "prepare_calibrated_eval", ROOT / "scripts/prepare_calibrated_eval.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


@pytest.fixture
def fixture_data():
    transcript = "Manager: Publish the minutes. Optional: Mention the folder."
    quote = "Publish the minutes."
    start = transcript.index(quote)
    base = {
        "dataset_id": "fixture-v1", "limitations": [], "cases": [{
            "case_id": "fixture-case", "meeting_id": "fixture-meeting",
            "question": "What should be published?", "mode": "qa", "split": "dev",
            "human_verified": False, "expected": {
                "type": "answer", "required_facts": ["Publish the minutes and mention the folder."],
                "gold_quotes": [quote], "gold_spans": [{
                    "char_start": start, "char_end": start + len(quote),
                    "quote_sha256": builder.sha256(quote)}],
            },
        }], "meetings": [{
            "meeting_id": "fixture-meeting", "transcript": transcript,
            "source": {"transcript_sha256": builder.sha256(transcript)},
        }],
    }
    calibration = {
        "calibration_id": "fixture-calibration", "human_verified": False,
        "agent_proposed_calibration": True, "independent_test": False, "policy": {},
        "source_dataset": {"sha256": builder.sha256(encode(base))},
        "round1": {"dataset_id": "fixture-regression", "case_ids": ["fixture-case"],
                   "case_count": 1},
        "cases": [{
            "case_id": "fixture-case", "meeting_id": "fixture-meeting",
            "human_verified": False, "agent_proposed_calibration": True,
            "original_question_sha256": builder.sha256(base["cases"][0]["question"]),
            "source_transcript_sha256": builder.sha256(transcript),
            "original_v1_required_facts": base["cases"][0]["expected"]["required_facts"],
            "minimum_required_facts": ["Publish the minutes."],
            "optional_context": ["Mention the folder."], "forbidden_behavior": [],
            "expected_response_kind": "answer", "contract_notes": [],
            "original_reference_span_indexes_for_minimum": [0],
            "evidence_span_supplement_suggestions": [],
        }],
    }
    return base, calibration


def test_calibration_preserves_comparison_inputs_and_original_rubric(fixture_data):
    base, calibration = fixture_data
    before = deepcopy((base, calibration))
    dataset = builder.build_calibrated_dataset(encode(base), encode(calibration))
    case = dataset["cases"][0]
    assert (base, calibration) == before
    assert case["question"] == base["cases"][0]["question"]
    assert dataset["meetings"][0]["transcript"] == base["meetings"][0]["transcript"]
    assert case["calibration"]["original_v1_expected"] == base["cases"][0]["expected"]
    assert case["expected"]["required_facts"] == ["Publish the minutes."]
    assert case["expected"]["optional_context"] == ["Mention the folder."]
    assert dataset["human_verified"] is False and dataset["independent_test"] is False
    assert case["benchmark_split"] == "regression"


@pytest.mark.parametrize("mutation,error", [
    ("base_question", "Original dataset hash"),
    ("question_hash", "Original question hash"),
    ("transcript_hash", "Source transcript hash"),
    ("supplement_hash", "Source span hash"),
    ("negative_span_index", "reference span index"),
    ("human_claim", "human verification"),
    ("rewritten_question", "Rewritten-question"),
])
def test_invalid_bindings_cannot_be_used_for_comparison(fixture_data, mutation, error):
    base, calibration = fixture_data
    row = calibration["cases"][0]
    if mutation == "base_question":
        base["cases"][0]["question"] = "A different user question"
    elif mutation == "question_hash":
        row["original_question_sha256"] = "stale"
    elif mutation == "transcript_hash":
        row["source_transcript_sha256"] = "stale"
    elif mutation == "supplement_hash":
        row["evidence_span_supplement_suggestions"] = [{
            "char_start": 0, "char_end": 7, "quote_sha256": "stale"}]
    elif mutation == "negative_span_index":
        row["original_reference_span_indexes_for_minimum"] = [-1]
    elif mutation == "human_claim":
        row["human_verified"] = True
    elif mutation == "rewritten_question":
        calibration["question_revision_proposals"] = [{"original_case_id": "fixture-case"}]
    with pytest.raises(ValueError, match=error):
        builder.build_calibrated_dataset(encode(base), encode(calibration))


def test_tracked_calibration_retains_provenance_and_question_identity():
    calibration = json.loads(builder.DEFAULT_CALIBRATION.read_text())
    manifest = json.loads((ROOT / "data/eval/agent-quality-v1.manifest.json").read_text())
    originals = {case["case_id"]: case for case in manifest["cases"]}
    assert set(originals) == {case["case_id"] for case in calibration["cases"]}
    for case in calibration["cases"]:
        assert case["human_verified"] is False
        assert case["agent_proposed_calibration"] is True
        original = originals[case["case_id"]]
        assert case["original_question_sha256"] == builder.sha256(original["question"])
        assert case["original_v1_required_facts"] == original["expected"]["required_facts"]
    assert '"transcript":' not in builder.DEFAULT_CALIBRATION.read_text()
    assert calibration["round1"]["case_count"] == 12
    assert sum(row["positive_control"] for row in calibration["round1"]["selection"]) == 3
    assert "aq-v1-ami-IS1000d-01" not in calibration["round1"]["case_ids"]
    assert calibration["question_revision_proposals"][0]["requires_fresh_baseline_and_candidate_runs"]


def test_optional_background_is_not_a_minimum_fact():
    calibration = json.loads(builder.DEFAULT_CALIBRATION.read_text())
    rows = {row["case_id"]: row for row in calibration["cases"]}
    for case_id, optional_phrase in [
        ("aq-v1-ami-ES2003d-01", "four euros"),
        ("aq-v1-ami-ES2003d-03", "cost constraints"),
        ("aq-v1-ami-TS3004a-02", "Technical-function"),
    ]:
        row = rows[case_id]
        assert optional_phrase in " ".join(row["optional_context"])
        assert optional_phrase not in " ".join(row["minimum_required_facts"])


def test_local_regression_is_reproducible_and_loads_without_human_claims():
    original = builder.LOCAL / "agent-quality-v1.json"
    if not original.exists():
        pytest.skip("Public original transcripts are local-only and are not redistributed")
    from meeting_agent.agent_evaluation import load_dataset

    output = builder.LOCAL / "agent-quality-round1-12.json"
    built = builder.build_calibrated_dataset(original.read_bytes(), builder.DEFAULT_CALIBRATION.read_bytes())
    builder.verify_local_sources(json.loads(original.read_bytes()),
                                 json.loads(builder.DEFAULT_CALIBRATION.read_bytes()))
    assert built == json.loads(output.read_text())
    loaded, _ = load_dataset(output)
    assert len(loaded["cases"]) == 12
    assert loaded["validation"]["original_and_supplement_span_hashes_verified"]
