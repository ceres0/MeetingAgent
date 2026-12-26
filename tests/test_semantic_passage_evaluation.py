"""Budget formula, matched-child causal control and one-time holdout isolation."""

import json

import pytest
from test_semantic_chunking_evaluation import SpyRetriever, _dataset, _selection, _write_json

from meeting_agent import semantic_passage_evaluation as evaluator
from meeting_agent.boundary_evaluation import canonical_hash
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import EvaluationProtocolError, _sha256


@pytest.fixture
def fixture(tmp_path):
    dataset = tmp_path / "qa.json"
    _write_json(dataset, _dataset())
    selection = _selection(tmp_path, family="refined")
    settings = Settings(_env_file=None, data_dir=tmp_path / "runtime")
    retriever = SpyRetriever(evaluator.frozen_settings(settings))
    return dataset, tmp_path / "report.json", selection, settings, retriever


def _run(fixture, **kwargs):
    dataset, output, selection, settings, retriever = fixture
    return evaluator.evaluate_semantic_passages(dataset, output, settings, selection_path=selection,
        retrieval_service=retriever, progress_callback=lambda _: None, **kwargs)


def test_matched_inventory_rankings_return_layer_and_fixed_pipeline(fixture):
    report = _run(fixture)
    assert report["status"] == "completed"
    assert report["protocol"]["arms"] == list(evaluator.ARMS)
    assert report["protocol"]["budget_rule"] == evaluator.BUDGET_RULE
    assert report["protocol"]["passage_config"]["target_parent_chars"] == 1000
    assert report["protocol"]["passage_config"]["max_parent_chars"] == 1500
    assert report["protocol"]["passage_config"]["min_parent_chars"] == 120
    assert len(fixture[-1].calls) == 20
    for _, _, _, _, planned, kwargs in fixture[-1].calls:
        assert planned == []
        assert kwargs == {"mode": "hybrid", "top_k": 6, "max_chars": 6000, "filters": None}
    for identifier in {row["source_meeting_id"] for row in report["builds"]}:
        rows = {row["arm"]: row for row in report["builds"] if row["source_meeting_id"] == identifier}
        assert rows[evaluator.MATCHED]["children_sha256"] == rows[evaluator.PASSAGE]["children_sha256"]
        assert rows[evaluator.PASSAGE]["index_reused_from_arm"] == evaluator.MATCHED
        assert rows[evaluator.MATCHED]["return_parent_spans"] == rows[evaluator.MACRO]["return_parent_spans"]
        assert rows[evaluator.PASSAGE]["canonical_macro_topic_spans"] == rows[evaluator.MACRO]["return_parent_spans"]
        assert rows[evaluator.PASSAGE]["return_layer"] == "budget_passage"
    for row in report["cases"]:
        assert row["arms"][evaluator.MATCHED]["candidate_ranking_sha256"] == row["arms"][evaluator.PASSAGE]["candidate_ranking_sha256"]
    assert report["paired_comparisons"]["return_granularity"]["case_count"] == 4
    serialized = fixture[1].read_text()
    for private in ("PRIVATE_SOURCE", "PRIVATE_TITLE", "PRIVATE_QUESTION", "PRIVATE_GOLD"):
        assert private not in serialized


def test_formula_and_macro_selection_frozen_before_question_read(fixture, monkeypatch):
    original = evaluator._load_dataset
    def guarded(path):
        frozen = json.loads(fixture[1].with_suffix(".preregistration.json").read_text())
        assert frozen["protocol"]["budget_rule"] == evaluator.BUDGET_RULE
        assert frozen["protocol"]["selected_macro_config"]["transition_weight"] == .35
        assert frozen["source_sha256"]["budget_parent_chunking.py"]
        return original(path)
    monkeypatch.setattr(evaluator, "_load_dataset", guarded)
    _run(fixture)


def test_gold_change_cannot_change_inventory_or_rankings(fixture):
    before = _run(fixture)
    data = json.loads(fixture[0].read_text())
    for case in data["cases"]:
        if case["expected"]["type"] == "answer":
            source = next(row["transcript"] for row in data["meetings"] if row["meeting_id"] == case["meeting_id"])
            start = source.index("Friday")
            case["expected"]["gold_spans"] = [{"char_start": start, "char_end": start + 6, "quote": "Friday"}]
    _write_json(fixture[0], data)
    after = _run((fixture[0], fixture[1].with_name("after.json"), *fixture[2:]))
    assert [row["children_sha256"] for row in before["builds"]] == [row["children_sha256"] for row in after["builds"]]
    for left, right in zip(before["cases"], after["cases"], strict=True):
        assert {arm: left["arms"][arm]["candidate_ranking_sha256"] for arm in evaluator.ARMS} == {
            arm: right["arms"][arm]["candidate_ranking_sha256"] for arm in evaluator.ARMS}


def test_long_source_has_real_passage_cuts_but_preserves_macro(fixture):
    data = _dataset()
    for meeting in data["meetings"]:
        meeting["transcript"] += "Alice: " + "A deployment requires a capacity review before final approval. " * 95
        meeting["transcript_sha256"] = _sha256(meeting["transcript"])
    _write_json(fixture[0], data)
    report = _run(fixture)
    assert report["status"] == "completed"
    for row in report["builds"]:
        if row["arm"] == evaluator.PASSAGE:
            assert len(row["return_parent_spans"]) > len(row["canonical_macro_topic_spans"])
            assert all(p["char_end"] - p["char_start"] <= 1500 for p in row["return_parent_spans"])
            assert all(any(m["char_start"] <= p["char_start"] < p["char_end"] <= m["char_end"]
                           for m in row["canonical_macro_topic_spans"]) for p in row["return_parent_spans"])


def _frozen_holdout_fixture(fixture):
    _run(fixture)
    profile_path = fixture[1].with_name("frozen-profile.json")
    profile = evaluator.freeze_passage_profile(fixture[1], profile_path)
    data = _dataset()
    for row in data["meetings"]:
        row["meeting_id"] = "holdout-" + row["meeting_id"]
        row["group_id"] = "holdout-" + row["group_id"]
        row["transcript"] += "\nA previously unseen source appendage."
        row["transcript_sha256"] = _sha256(row["transcript"])
    for row in data["cases"]:
        row["meeting_id"] = "holdout-" + row["meeting_id"]
        row["case_id"] = "holdout-" + row["case_id"]
    path = fixture[0].with_name("holdout.json")
    _write_json(path, data)
    holdout = (path, fixture[1].with_name("holdout-report.json"), *fixture[2:])
    return holdout, profile_path, profile


def test_holdout_uses_two_frozen_arms_only_once(fixture, monkeypatch):
    holdout, path, profile = _frozen_holdout_fixture(fixture)
    assert profile["chosen_arm"] in evaluator.BUDGET_ARMS
    before = len(fixture[-1].calls)
    report = _run(holdout, phase="holdout", profile_path=path)
    assert report["status"] == "completed"
    assert report["protocol"]["arms"] == [evaluator.BASELINE, profile["chosen_arm"]]
    assert len(fixture[-1].calls) - before == 8
    assert report["dataset"]["source_disjoint_from_regression"] is True
    assert report["dataset"]["reused_regression_not_blind"] is False
    assert json.loads(path.read_text())["holdout_started_at"]
    monkeypatch.setattr(evaluator, "_load_dataset", lambda _: pytest.fail("Holdout opened twice"))
    with pytest.raises(EvaluationProtocolError, match="already consumed"):
        _run((holdout[0], holdout[1].with_name("second-holdout.json"), *holdout[2:]), phase="holdout", profile_path=path)


def test_holdout_rejects_regression_source_and_profile_tampering(fixture):
    holdout, path, _ = _frozen_holdout_fixture(fixture)
    leaked = (fixture[0], holdout[1], *holdout[2:])
    with pytest.raises(EvaluationProtocolError, match="independent"):
        _run(leaked, phase="holdout", profile_path=path)
    profile = json.loads(path.read_text())
    assert profile["holdout_started_at"] is None
    profile["chosen_arm"] = evaluator.MACRO
    _write_json(path, profile)
    with pytest.raises(EvaluationProtocolError, match="declared regression objective"):
        _run((holdout[0], holdout[1].with_name("tampered.json"), *holdout[2:]), phase="holdout", profile_path=path)


def test_no_silent_protocol_fallback_and_no_profile_from_failures(fixture):
    fixture[-1].tamper = lambda trace: {**trace, "actual_mode": "bm25"}
    report = _run(fixture)
    assert report["status"] == "completed_with_errors"
    assert report["paired_comparisons"]["return_granularity"]["case_count"] == 0
    with pytest.raises(EvaluationProtocolError, match="complete"):
        evaluator.freeze_passage_profile(fixture[1], fixture[1].with_name("profile.json"))


def test_freeze_rejects_changed_source_snapshot_and_overwrite(fixture):
    _run(fixture)
    profile_path = fixture[1].with_name("profile.json")
    evaluator.freeze_passage_profile(fixture[1], profile_path)
    with pytest.raises(EvaluationProtocolError, match="overwrite"):
        evaluator.freeze_passage_profile(fixture[1], profile_path)
    report = json.loads(fixture[1].read_text())
    report["source_sha256"]["schemas.py"] = canonical_hash("changed")
    _write_json(fixture[1], report)
    with pytest.raises(EvaluationProtocolError, match="implementation changed"):
        evaluator.freeze_passage_profile(fixture[1], profile_path.with_name("new-profile.json"))
