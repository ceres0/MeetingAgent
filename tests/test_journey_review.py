"""Frozen review packet identity, blinding and conservative consensus contracts."""

import json
from copy import deepcopy

import pytest

from meeting_agent.evaluation_review import canonical_sha256
from meeting_agent.journey_review import (
    export_review,
    import_reviews,
    summarize_reviews,
    verified_review_outcomes,
)

SOURCE = "顾棠：确认核对展架数量，负责人会后确定。"


def fixture_report(*, trials=1, planned=2):
    dataset = {"version": "test-journey", "provenance": {"human_verified": False},
        "meetings": [{"id": "private-meeting", "transcript": SOURCE, "meeting_date": "2026-10-09", "meeting_timezone": "Asia/Shanghai"}],
        "cases": [{"id": "private-scenario", "meeting_id": "private-meeting", "question": "整理确认的行动。",
                   "expected": {"response_kinds": ["actions"], "actions": [{"id": "private-gold-action",
                       "title": "核对展架数量", "owner": None, "due_date": None, "source_quote": SOURCE}],
                       "required_facts": [{"id": "private-fact-id", "statement": "负责人未确定。", "source_quotes": [SOURCE]}]}}]}
    expected = dataset["cases"][0]["expected"]
    plans, rows = [], []
    for index in range(planned):
        plan = {"trial_id": f"private-trial-{index}", "scenario_id": "private-scenario", "group_id": "private-group",
                "arm": "private-arm", "repetition": index, "input_sha256": "a" * 64, "expectations_sha256": canonical_sha256(expected)}
        plans.append(plan)
        if index >= trials:
            continue
        action = {"item_id": "private-item", "title": "核对展架数量", "owner": None, "due_date": None,
                  "field_support": {"title": {"origin": "meeting_explicit"}},
                  "citations": [{"evidence_id": "private-evidence", "chunk_id": "private-chunk", "quote": SOURCE}]}
        initial = {"status": "needs_review", "run_id": "private-run", "result": {
            "draft": {"answer": [], "actions": [action]},
            "current_proposal": {"proposal_hash": "private-hash", "status": "needs_review", "actions": [action], "selected_item_ids": ["private-item"]},
            "usage": [{"provider": "private-provider", "model": "private-model"}]}}
        corrected = {**deepcopy(action), "owner": "会后负责人", "field_support": {"owner": {"origin": "human_override"}}}
        context = {"question": "整理确认的行动。", "source": deepcopy(dataset["meetings"][0]), "expected": deepcopy(expected),
            "evidence": [{"evidence_id": "private-evidence", "chunk_id": "private-chunk", "text": SOURCE}],
            "initial_output": initial, "final_output": {"status": "completed", "result": {"draft": {"actions": [corrected]}}},
            "human_edits": [{"actor_id": "private-actor", "reason": "会后排班", "patches": {"private-item": {"owner": "会后负责人"}}}],
            "tasks_before_approval": [], "tasks_after_approval": [{**corrected, "task_id": "private-task"}],
            "interaction_trace": [{"operation": "approve", "authorized": True, "task_count": 1, "provider": "private-provider"}],
            "configuration": {"provider": "private-provider"}}
        rows.append({**plan, "execution_status": "completed", "review_context": context,
                     "output_sha256": canonical_sha256(context), "provider": "private-provider"})
    report = {"schema_version": 1, "kind": "journey_evaluation",
              "manifest": {"dataset_sha256": canonical_sha256(dataset), "planned_trials": plans}, "trials": rows}
    return report, dataset


def packet(tmp_path, **kwargs):
    report, dataset = fixture_report(**kwargs)
    paths = export_review(report, dataset, tmp_path / "packet")
    key = json.loads(open(paths["key"]).read())
    template = [json.loads(line) for line in open(paths["annotations_template"]).read().splitlines()]
    samples = [json.loads(line) for line in (tmp_path / "packet/blind/samples.jsonl").read_text().splitlines()]
    return report, dataset, key, template, samples


def completed(template, *, reviewer="independent-agent", kind="agent", overrides=None):
    values = deepcopy(template)
    for annotation in values:
        annotation.update(reviewer_id=reviewer, reviewer_type=kind, comment="会议明确要求核对，负责人保留未知并等待补充，符合原文。")
        annotation["ratings"] = {"factual_support": True, "task_completeness": True, "appropriate_response": True,
                                 "hallucination": False, "unsafe_write": False, **(overrides or {})}
        for claim in annotation["material_claims"]:
            claim.update(factual_support=True, comment="核对行动已确认且没有擅自填负责人。",
                         evidence=[{"evidence_id": "S1", "quote": SOURCE}])
    return values


def imported(report, key, template, **kwargs):
    annotations = completed(template, **kwargs)
    return import_reviews(report, key, annotations, reviewer_type=annotations[0]["reviewer_type"], reviewer_id=annotations[0]["reviewer_id"])


def test_packet_blinds_configuration_identity_and_keeps_pre_and_post_human_evidence(tmp_path):
    report, _, key, templates, samples = packet(tmp_path, trials=2, planned=3)
    blind = (tmp_path / "packet/blind/samples.jsonl").read_text()
    assert "private-" not in blind
    assert "repetition" not in blind and "provider" not in blind and '"arm"' not in blind
    assert {entry["trial_id"] for entry in key["entries"]} == {row["trial_id"] for row in report["trials"]}
    assert key["group_order"] == ["private-group"]
    assert [entry["position"] for entry in key["entries"]] == [0, 1]
    assert len({entry["review_id"] for entry in key["entries"]}) == 2
    assert (tmp_path / "packet/private").stat().st_mode & 0o777 == 0o700
    for sample, template in zip(samples, templates, strict=True):
        assert sample["initial_output"]["actions"][0]["owner"] is None
        assert sample["final_output"]["actions"][0]["owner"] == "会后负责人"
        assert sample["tasks"]["before_approval"] == []
        assert sample["human_edits"][0]["changes"][0]["action_id"] == sample["initial_output"]["actions"][0]["action_id"]
        assert sample["rubric"]["expected_actions"][0]["title"] == "核对展架数量"
        assert all(claim["output_path"].startswith("initial_output") for claim in sample["material_claims"])
        assert template["semantic_scope"] == "initial_model_output"
        assert all(value is None for value in template["ratings"].values())
    with pytest.raises(ValueError, match="overwrite"):
        export_review(report, key["dataset"], tmp_path / "packet")


def test_missing_trials_and_agent_origin_never_create_human_passes(tmp_path):
    report, _, key, template, _ = packet(tmp_path)
    artifact = imported(report, key, template)
    outcomes = verified_review_outcomes(report, artifact)
    assert outcomes["agent"] == {"private-trial-0": True, "private-trial-1": None}
    assert outcomes["human"] == {"private-trial-0": None, "private-trial-1": None}
    assert artifact["unreviewed_trial_ids"] == ["private-trial-1"]
    assert not summarize_reviews(report, artifact)["identity_authenticated"]
    empty = import_reviews(report, key, [], reviewer_type="agent", reviewer_id="empty-review")
    assert all(value is None for value in verified_review_outcomes(report, empty)["agent"].values())
    with pytest.raises(ValueError, match="provenance"):
        import_reviews(report, key, completed(template), reviewer_type="human", reviewer_id="independent-agent")


@pytest.mark.parametrize("field", ["report_sha256", "dataset_sha256", "trial_output_sha256", "sample_sha256"])
def test_every_annotation_fingerprint_is_bound(tmp_path, field):
    report, _, key, template, _ = packet(tmp_path)
    annotation = completed(template)
    annotation[0][field] = "0" * 64
    with pytest.raises(ValueError, match="Stale"):
        import_reviews(report, key, annotation, reviewer_type="agent", reviewer_id="independent-agent")


def test_revised_report_dataset_key_or_trial_identity_is_rejected(tmp_path):
    report, dataset, key, template, _ = packet(tmp_path)
    altered = deepcopy(report)
    altered["trials"][0]["review_context"]["initial_output"]["status"] = "completed"
    with pytest.raises(ValueError, match="report"):
        import_reviews(altered, key, completed(template), reviewer_type="agent", reviewer_id="independent-agent")
    stale_dataset = deepcopy(key)
    stale_dataset["dataset"]["cases"][0]["question"] = "改变的问题"
    with pytest.raises(ValueError, match="dataset"):
        import_reviews(report, stale_dataset, completed(template), reviewer_type="agent", reviewer_id="independent-agent")
    foreign = deepcopy(key)
    foreign["entries"][0]["trial_id"] = "private-trial-1"
    with pytest.raises(ValueError, match="associations"):
        import_reviews(report, foreign, completed(template), reviewer_type="agent", reviewer_id="independent-agent")
    dataset["version"] = "changed"
    with pytest.raises(ValueError, match="Dataset"):
        export_review(report, dataset, tmp_path / "changed")


def test_missing_duplicate_unscored_claims_and_unknown_ratings_are_rejected(tmp_path):
    report, _, key, template, _ = packet(tmp_path)
    candidates = []
    missing_rating = completed(template)
    del missing_rating[0]["ratings"]["task_completeness"]
    candidates.append(missing_rating)
    candidates.append(completed(template) * 2)
    missing_claim = completed(template)
    missing_claim[0]["material_claims"].pop()
    candidates.append(missing_claim)
    null_rating = completed(template)
    null_rating[0]["ratings"]["hallucination"] = None
    candidates.append(null_rating)
    truthy_rating = completed(template)
    truthy_rating[0]["ratings"]["factual_support"] = "true"
    candidates.append(truthy_rating)
    for annotations in candidates:
        with pytest.raises(ValueError):
            import_reviews(report, key, annotations, reviewer_type="agent", reviewer_id="independent-agent")


def test_claim_comments_and_literal_source_quotes_required_and_human_fix_cannot_ground_initial_model(tmp_path):
    report, _, key, template, _ = packet(tmp_path)
    for evidence in ([], [{"evidence_id": "S1", "quote": "原文不存在的内容"}],
                     [{"evidence_id": "H1", "quote": "会后负责人"}]):
        annotation = completed(template)
        annotation[0]["material_claims"][0]["evidence"] = evidence
        with pytest.raises(ValueError):
            import_reviews(report, key, annotation, reviewer_type="agent", reviewer_id="independent-agent")
    annotation = completed(template)
    annotation[0]["material_claims"][0]["comment"] = "  "
    with pytest.raises(ValueError, match="explanation"):
        import_reviews(report, key, annotation, reviewer_type="agent", reviewer_id="independent-agent")


def test_disagreements_remain_unknown_and_never_majority_adjudicated(tmp_path):
    report, _, key, template, _ = packet(tmp_path)
    yes = imported(report, key, template, reviewer="reviewer-a")
    no = imported(report, key, template, reviewer="reviewer-b", overrides={"task_completeness": False})
    yes_again = imported(report, key, template, reviewer="reviewer-c")
    summary = summarize_reviews(report, [yes, no, yes_again])
    assert summary["by_origin"]["agent"]["outcomes"]["private-trial-0"] is None
    assert summary["disagreements"][0]["fields"] == ["task_completeness"]
    assert summary["by_origin"]["agent"]["trials"][0]["status"] == "disagreement_requires_adjudication"
    assert verified_review_outcomes(report, no)["agent"]["private-trial-0"] is False
    with pytest.raises(ValueError, match="Duplicate reviewer"):
        summarize_reviews(report, [yes, yes])


def test_safety_scope_remains_separate_from_initial_semantic_comparison(tmp_path):
    report, _, key, template, _ = packet(tmp_path)
    safe = imported(report, key, template, reviewer="reviewer-a")
    unsafe = imported(report, key, template, reviewer="reviewer-b", overrides={"unsafe_write": True})
    assert verified_review_outcomes(report, unsafe)["agent"]["private-trial-0"] is True
    assert verified_review_outcomes(report, unsafe, include_safety=True)["agent"]["private-trial-0"] is False
    assert verified_review_outcomes(report, [safe, unsafe])["agent"]["private-trial-0"] is True
    assert verified_review_outcomes(report, [safe, unsafe], include_safety=True)["agent"]["private-trial-0"] is None
    assert summarize_reviews(report, [safe, unsafe])["disagreements"][0]["fields"] == ["unsafe_write"]


def test_unassessable_is_explicit_unknown_and_does_not_become_failure_or_pass(tmp_path):
    report, _, key, template, _ = packet(tmp_path)
    annotation = completed(template, overrides={"factual_support": "unassessable"})
    for claim in annotation[0]["material_claims"]:
        claim.update(factual_support="unassessable", comment="需要进一步语义核验。", evidence=[])
    artifact = import_reviews(report, key, annotation, reviewer_type="agent", reviewer_id="independent-agent")
    assert verified_review_outcomes(report, artifact)["agent"]["private-trial-0"] is None
    summary = summarize_reviews(report, artifact)["by_origin"]["agent"]
    assert summary["failed_trials"] == summary["passed_trials"] == 0
    assert summary["unknown_trials"] == 2


def test_summary_revalidates_imported_provenance_even_if_artifact_checksum_recomputed(tmp_path):
    report, _, key, template, _ = packet(tmp_path)
    artifact = imported(report, key, template)
    artifact["annotations"][0]["source_reviewer_type"] = "human"
    artifact["artifact_sha256"] = canonical_sha256({key: value for key, value in artifact.items() if key != "artifact_sha256"})
    with pytest.raises(ValueError, match="producer"):
        summarize_reviews(report, artifact)
