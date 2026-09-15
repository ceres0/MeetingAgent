"""Integrity checks for source hydration and annotation provenance, without local data."""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path

import pytest

from meeting_agent.evaluation_dataset import review_content_sha256, validate_review_binding

_SPEC = importlib.util.spec_from_file_location(
    "prepare_agent_eval", Path(__file__).resolve().parents[1] / "scripts/prepare_agent_eval.py")
prep = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(prep)


@pytest.fixture
def corpus(tmp_path):
    transcript = "[00:01] Project Manager: The team will publish the minutes.\nDone."
    quote = "The team will publish the minutes."
    (tmp_path / "meetings").mkdir()
    (tmp_path / "meetings/ami-ES2099a.json").write_text(json.dumps({
        "title": "Fixture only", "meeting_date": None, "transcript": transcript}))
    record = {"record_id": "ami-ES2099a", "group_id": "ami:ES2099", "visibility": "public",
              "meeting_file": "meetings/ami-ES2099a.json", "transcript_sha256": prep.sha256(transcript),
              "source_corpus": "ami", "source_id": "ES2099a", "source_transcript": "fixture.txt",
              "split": "train", "split_origin": "fixture", "source_split": None,
              "date_origin": "not_provided", "language": "en"}
    (tmp_path / "records.jsonl").write_text(json.dumps(record) + "\n")
    manifest = {"dataset_id": "fixture", "human_verified": False, "independent_test": False,
                "annotation_provenance": prep.PROVENANCE, "excluded_prior_groups": [],
                "meetings": [{"meeting_id": record["record_id"], "group_id": record["group_id"],
                              "split": "dev", "transcript_sha256": record["transcript_sha256"]}],
                "cases": [{"case_id": "one", "meeting_id": record["record_id"], "split": "dev",
                           "question": "What will the team publish?", "mode": "qa",
                           "human_verified": False, "independent_test": False,
                           "annotation_provenance": prep.PROVENANCE,
                           "expected": {"type": "answer", "required_facts": ["Publish the minutes."],
                                        "gold_spans": [{"char_start": transcript.index(quote),
                                                        "char_end": transcript.index(quote) + len(quote),
                                                        "quote_sha256": prep.sha256(quote)}]}}]}
    return tmp_path, manifest


def test_hydrates_only_frozen_source_and_preserves_unknown_date(corpus):
    path, manifest = corpus
    original = deepcopy(manifest)
    data = prep.hydrate_manifest(manifest, path)
    assert manifest == original
    assert data["meetings"][0]["meeting_date"] is None
    assert data["meetings"][0]["source"]["prepared_split"] == "train"
    assert data["cases"][0]["expected"]["gold_quotes"] == ["The team will publish the minutes."]
    assert data["validation"]["human_verified_cases"] == 0
    assert prep.hydrate_manifest(manifest, path) == data


@pytest.mark.parametrize("mutation", ["private", "source_change", "source_path_escape"])
def test_rejects_private_changed_or_escaped_prepared_source(corpus, mutation):
    path, manifest = corpus
    record = json.loads((path / "records.jsonl").read_text())
    if mutation == "private":
        record["visibility"] = "private"
    elif mutation == "source_change":
        record["transcript_sha256"] = "changed"
    else:
        record["meeting_file"] = "../outside.json"
    (path / "records.jsonl").write_text(json.dumps(record))
    with pytest.raises(ValueError):
        prep.hydrate_manifest(manifest, path)


@pytest.mark.parametrize("target", ["dataset", "case"])
def test_builder_never_promotes_agent_labels_to_human_gold(corpus, target):
    path, manifest = corpus
    (manifest if target == "dataset" else manifest["cases"][0])["human_verified"] = True
    with pytest.raises(ValueError, match="unreviewed"):
        prep.hydrate_manifest(manifest, path)


def test_prior_ami_session_excludes_whole_series(corpus):
    path, manifest = corpus
    excluded = prep.prior_groups({"meetings": [{"meeting_id": "ami-ES2099d"}]})
    with pytest.raises(ValueError, match="Previously evaluated"):
        prep.hydrate_manifest(manifest, path, excluded_groups=excluded)
    manifest["prior_evaluations"] = [{"meeting_ids": ["ami-ES2099b"]}]
    with pytest.raises(ValueError, match="Previously evaluated"):
        prep.hydrate_manifest(manifest, path)


def test_rejects_group_split_leakage_even_with_different_session_ids(corpus):
    path, manifest = corpus
    data = prep.hydrate_manifest(manifest, path)
    second = {**data["meetings"][0], "meeting_id": "ami-ES2099b", "split": "test"}
    data["meetings"].append(second)
    with pytest.raises(ValueError, match="Group crosses"):
        prep.validate_dataset(data)


@pytest.mark.parametrize("mutation", ["quote", "offset", "hash", "repeated"])
def test_rejects_false_moved_and_ambiguous_evidence(corpus, mutation):
    path, manifest = corpus
    data = prep.hydrate_manifest(manifest, path)
    expected = data["cases"][0]["expected"]
    if mutation == "quote":
        expected["gold_quotes"][0] = "The team will publish a budget."
    elif mutation == "offset":
        expected["gold_spans"][0]["char_start"] += 1
    elif mutation == "hash":
        expected["gold_spans"][0]["quote_sha256"] = "changed"
    else:
        data["meetings"][0]["transcript"] += "\n" + expected["gold_quotes"][0]
        data["meetings"][0]["source"]["transcript_sha256"] = prep.sha256(data["meetings"][0]["transcript"])
    with pytest.raises(ValueError):
        prep.validate_dataset(data)


def test_rejects_case_and_meeting_split_mismatch(corpus):
    path, manifest = corpus
    manifest["cases"][0]["split"] = "test"
    with pytest.raises(ValueError, match="Case split"):
        prep.hydrate_manifest(manifest, path)


def test_review_template_stays_unfilled_and_separate_from_output_grading(corpus):
    path, manifest = corpus
    data = prep.hydrate_manifest(manifest, path)
    template = prep.annotation_review_template(data)
    assert template["human_verified"] is False
    assert template["manifest_sha256"] == data["manifest_sha256"]
    assert all(value is None for value in template["cases"][0]["source_review"].values())
    review = prep.render_annotation_review(data)
    assert "待人工审核" in review and "The team will publish the minutes." in review
    assert "不" in review  # The source-review limitations remain visible to reviewers.


def approved_reviews(dataset):
    """Test fixture attestation, never a production human review."""
    reviews = prep.annotation_review_template(dataset)
    reviews["reviewer_type"] = "human"
    for row in reviews["cases"]:
        row["source_review"].update(
            decision="approved", reviewer="Test fixture reviewer",
            reviewed_at="2026-09-14T08:00:00+00:00", notes="Fixture only; source checked.",
            question_is_unambiguous_or_intentionally_clarify=True,
            required_facts_supported=True, quotes_sufficient_in_context=True)
    return reviews


def test_human_review_import_preserves_authorship_and_nonindependence(corpus):
    path, manifest = corpus
    dataset = prep.hydrate_manifest(manifest, path)
    result = prep.import_source_reviews(dataset, approved_reviews(dataset))
    assert result["human_verified"] is True
    assert result["validation"]["human_verified_cases"] == 1
    assert result["annotation_provenance"] == prep.PROVENANCE
    assert result["independent_test"] is False
    assert dataset["human_verified"] is False
    assert review_content_sha256(dataset) == review_content_sha256(result)
    validate_review_binding(result)


@pytest.mark.parametrize("mutation", ["agent", "binding", "missing_case", "duplicate_case",
                                     "missing_reviewer", "naive_time", "unconfirmed_check"])
def test_source_review_requires_human_attestation_binding_and_complete_checks(corpus, mutation):
    path, manifest = corpus
    dataset = prep.hydrate_manifest(manifest, path)
    reviews = approved_reviews(dataset)
    if mutation == "agent":
        reviews["reviewer_type"] = "agent"
    elif mutation == "binding":
        reviews["dataset_sha256"] = "other-run"
    elif mutation == "missing_case":
        reviews["cases"] = []
    elif mutation == "duplicate_case":
        reviews["cases"] *= 2
    elif mutation == "missing_reviewer":
        reviews["cases"][0]["source_review"]["reviewer"] = ""
    elif mutation == "naive_time":
        reviews["cases"][0]["source_review"]["reviewed_at"] = "2026-09-14T08:00:00"
    else:
        reviews["cases"][0]["source_review"]["required_facts_supported"] = None
    with pytest.raises(ValueError):
        prep.import_source_reviews(dataset, reviews)


def test_changes_requested_cannot_be_promoted_to_human_verified(corpus):
    path, manifest = corpus
    dataset = prep.hydrate_manifest(manifest, path)
    reviews = approved_reviews(dataset)
    reviews["cases"][0]["source_review"]["decision"] = "changes_requested"
    result = prep.import_source_reviews(dataset, reviews)
    assert result["human_verified"] is False
    assert result["annotation_status"] == "changes_requested"
    validate_review_binding(result)


@pytest.mark.parametrize("mutation", ["question", "expected_fact", "expected_type", "source",
                                     "transcript", "split", "meeting_split", "provenance"])
def test_approved_dataset_rejects_post_review_content_changes(corpus, mutation):
    path, manifest = corpus
    dataset = prep.hydrate_manifest(manifest, path)
    result = prep.import_source_reviews(dataset, approved_reviews(dataset))
    if mutation == "question":
        result["cases"][0]["question"] = "What is the procurement budget?"
    elif mutation == "expected_fact":
        result["cases"][0]["expected"]["required_facts"] = ["Spend one million euros."]
    elif mutation == "expected_type":
        result["cases"][0]["expected"]["type"] = "abstain"
    elif mutation == "source":
        result["meetings"][0]["source"]["transcript_sha256"] = "other-source"
    elif mutation == "transcript":
        result["meetings"][0]["transcript"] += " Spend one million euros."
    elif mutation == "split":
        result["cases"][0]["split"] = "test"
    elif mutation == "meeting_split":
        result["meetings"][0]["split"] = "test"
    else:
        result["independent_test"] = True
    with pytest.raises(ValueError, match="content changed"):
        validate_review_binding(result)


def test_partial_approval_cannot_bypass_content_binding_or_claim_full_approval(corpus):
    path, manifest = corpus
    second = deepcopy(manifest["cases"][0])
    second["case_id"] = "two"
    manifest["cases"].append(second)
    dataset = prep.hydrate_manifest(manifest, path)
    reviews = approved_reviews(dataset)
    reviews["cases"][1]["source_review"]["decision"] = "changes_requested"
    result = prep.import_source_reviews(dataset, reviews)
    assert result["human_verified"] is False
    assert result["cases"][0]["human_verified"] is True
    assert result["cases"][1]["human_verified"] is False
    validate_review_binding(result)
    changed = deepcopy(result)
    changed["cases"][0]["expected"]["required_facts"] = ["A changed fact."]
    with pytest.raises(ValueError, match="content changed"):
        validate_review_binding(changed)
    changed = deepcopy(result)
    changed["human_verified"] = True
    with pytest.raises(ValueError, match="all cases"):
        validate_review_binding(changed)
    changed = deepcopy(result)
    del changed["human_review_metadata"]
    with pytest.raises(ValueError, match="metadata"):
        validate_review_binding(changed)


@pytest.mark.parametrize("mutation", ["missing_record", "changed_record", "case_flag", "reviewer_type"])
def test_review_records_and_flags_cannot_be_mixed_after_import(corpus, mutation):
    path, manifest = corpus
    dataset = prep.hydrate_manifest(manifest, path)
    result = prep.import_source_reviews(dataset, approved_reviews(dataset))
    if mutation == "missing_record":
        del result["cases"][0]["source_review"]
    elif mutation == "changed_record":
        result["cases"][0]["source_review"]["decision"] = "changes_requested"
    elif mutation == "case_flag":
        result["cases"][0]["human_verified"] = False
    else:
        result["human_review_metadata"]["reviewer_type"] = "agent"
    with pytest.raises(ValueError):
        validate_review_binding(result)


def test_unreviewed_dataset_needs_no_review_digest(corpus):
    path, manifest = corpus
    dataset = prep.hydrate_manifest(manifest, path)
    validate_review_binding(dataset)
    dataset["cases"][0]["human_verified"] = True
    with pytest.raises(ValueError, match="metadata"):
        validate_review_binding(dataset)


@pytest.mark.parametrize("flag", ["true", 1, None])
def test_review_flag_cannot_use_truthy_nonboolean_to_bypass_binding(corpus, flag):
    path, manifest = corpus
    dataset = prep.hydrate_manifest(manifest, path)
    dataset["human_verified"] = flag
    with pytest.raises(ValueError, match="booleans"):
        validate_review_binding(dataset)


def test_tracked_manifest_carries_no_transcripts_or_source_quotes():
    manifest = json.loads(prep.DEFAULT_MANIFEST.read_text())
    assert len(manifest["meetings"]) == 8 and len(manifest["cases"]) == 24
    assert manifest["human_verified"] is False and manifest["independent_test"] is False
    assert all("transcript" not in meeting for meeting in manifest["meetings"])
    assert all("gold_quotes" not in case["expected"] for case in manifest["cases"])
    used = set(manifest["excluded_prior_groups"])
    assert not used & {meeting["group_id"] for meeting in manifest["meetings"]}
    assert {case["split"] for case in manifest["cases"]} == {"dev", "test"}
