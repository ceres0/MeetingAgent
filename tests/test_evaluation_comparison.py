"""Paired comparisons must not manufacture gains from missing or mismatched data."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from meeting_agent.evaluation_comparison import compare_evaluations
from meeting_agent.evaluation_review import (
    _template,
    canonical_sha256,
    import_annotations,
    output_fingerprint,
)


def report_fixture(count=4):
    configuration = {
        "provider": "deepseek", "model": "test-model", "provider_endpoint": "https://provider.invalid",
        "thinking": "enabled", "reasoning_effort": "high", "max_output_tokens": 8192,
        "max_context_chars": 6000, "llm_timeout_seconds": 60.0, "retrieval_fallback": False,
        "retrieval_candidates": 20, "fake": False, "retrieval_modes": ["bm25"],
        "prompt_version": "before", "repetitions": 1, "split": "regression", "case_ids": [],
    }
    rows = []
    for index in range(count):
        rows.append({
            "evaluation_id": f"run-{index}", "case_id": f"case-{index}",
            "source_meeting_id": f"meeting-{index // 2}", "group_id": f"group-{index // 2}",
            "split": "regression", "retrieval_mode": "bm25", "repetition": 1,
            "question": "Who owns the work?", "mode": "qa", "status": "completed",
            "actual_retrieval_mode": "bm25", "fallback": False,
            "expected": {"type": "answer", "required_facts": ["Lee owns the work."],
                         "gold_quotes": ["Lee owns the work."]},
            "result": {
                "draft": {"answer": [{"text": "Lee owns the work.", "citations": [
                    {"chunk_id": "evidence-1", "quote": "Lee owns the work."}]}],
                    "actions": [], "uncertainties": [], "insufficient_evidence": False},
                "evidence": [{"chunk_id": "evidence-1", "text": "Lee owns the work."}],
                "retrieval_diagnostics": {"requested_mode": "bm25", "actual_mode": "bm25", "fallback": False},
                "usage": [{"provider": "deepseek", "model": "test-model", "configured_thinking": "enabled",
                           "effective_thinking": "enabled", "input_tokens": 100, "output_tokens": 20,
                           "requests": 1, "unknown_usage": False}],
            },
            "audit": {"automatic_passed": True, "validation_errors": [], "checks": {
                "no_execution_before_approval": True, "run_did_not_fail": True,
                "answer_returned": True, "grounding_contract_valid": True, "qa_has_no_actions": True,
            }},
            "latency_ms": (index + 1) * 100, "latency_scope": "full workflow excluding index preparation",
        })
    return {
        "schema_version": 2, "kind": "agent_end_to_end_evaluation", "complete": True,
        "dataset_sha256": "d" * 64, "configuration": configuration,
        "config_sha256": canonical_sha256(configuration), "source_sha256": {"workflow.py": "a" * 64},
        "planned_runs": count, "cases": rows,
        "planned_evaluations": [
            {key: row[key] for key in ["evaluation_id", "case_id", "source_meeting_id", "group_id", "split",
                                      "retrieval_mode", "repetition"]} | {"expected_type": "answer"}
            for row in rows
        ],
    }


def annotations(report, passing=None, *, reviewer_type="agent", unassessable=False):
    digest = canonical_sha256(report)
    raw, entries = [], []
    for index, row in enumerate(report["cases"]):
        review_id = f"review-{index}"
        review = _template(row, review_id, digest)
        full = passing is None or passing[index]
        review.update(reviewer_type=reviewer_type, reviewer_id="reviewer-1", overall="full" if full else "partial",
                      status_appropriate=True, response_is_abstention=False, reason="Reviewed against the same rubric.")
        for fact in review["facts"]:
            fact.update(covered=full, reason="Fact review")
        for claim in review["claims"]:
            claim.update(correct=full, grounded=full, reason="Claim review")
        for citation in review["citations"]:
            citation.update(entails=full, reason="Entailment review")
        if unassessable:
            review.update(overall="unassessable", status_appropriate=None)
        raw.append(review)
        entries.append({"review_id": review_id, "evaluation_id": row["evaluation_id"],
                        "output_fingerprint": output_fingerprint(row)})
    return import_annotations(report, raw, {"schema_version": 1, "report_sha256": digest, "entries": entries},
                              reviewer_type=reviewer_type, reviewer_id="reviewer-1")


def compare(before, after, passing_before=None, passing_after=None, **kwargs):
    return compare_evaluations(before, after, annotations(before, passing_before), annotations(after, passing_after),
                               iterations=200, **kwargs)


def update_config(report, **changes):
    report["configuration"].update(changes)
    report["config_sha256"] = canonical_sha256(report["configuration"])


def codex_report_fixture():
    report = report_fixture()
    update_config(report, provider="openai-codex", provider_endpoint=None, thinking=None,
                  reasoning_effort="low", max_output_tokens=None)
    for row in report["cases"]:
        for usage in row["result"]["usage"]:
            usage.update(provider="openai-codex", configured_thinking=None, effective_thinking=None)
    return report


def test_codex_comparison_accepts_sdk_specific_unset_parameters():
    before = codex_report_fixture()
    compare(before, copy.deepcopy(before))


def test_codex_comparison_requires_a_pinned_model_and_observed_model_match():
    before = codex_report_fixture()
    default = copy.deepcopy(before)
    update_config(default, model="sdk-default")
    with pytest.raises(ValueError, match="CODEX_MODEL"):
        compare(default, default)
    inherited_effort = copy.deepcopy(before)
    update_config(inherited_effort, reasoning_effort=None)
    with pytest.raises(ValueError, match="CODEX_REASONING_EFFORT"):
        compare(inherited_effort, inherited_effort)
    changed = copy.deepcopy(before)
    changed["cases"][0]["result"]["usage"][0]["model"] = "unexpected-model"
    with pytest.raises(ValueError, match="model does not match"):
        compare(before, changed)


def update_row_and_plan(report, key, value, index=0):
    report["cases"][index][key] = value
    if key in report["planned_evaluations"][index]:
        report["planned_evaluations"][index][key] = value


def test_paired_positive_negative_controls_and_resource_metrics():
    before, after = report_fixture(), report_fixture()
    after["cases"].reverse()
    for row in after["cases"]:
        row["latency_ms"] += 50
        row["result"]["usage"][0]["input_tokens"] += 25
    result = compare(before, after, [False, True, False, True], [True, False, False, True])
    assert result["baseline"]["complete_task_runs"] == 2
    assert result["candidate"]["complete_task_rate"] == .5
    assert result["complete_task_rate_difference"] == 0
    assert result["changes"]["resolved"] == ["case-0"]
    assert result["changes"]["regressed"] == ["case-1"]
    assert result["changes"]["still_failed"] == ["case-2"]
    assert result["changes"]["passed_both"] == ["case-3"]
    assert result["changes"]["paired_run_counts"] == dict.fromkeys(
        ["resolved", "regressed", "still_failed", "passed_both"], 1)
    assert result["candidate"]["semantic"]["missing_required_facts"] == 2
    assert result["candidate"]["semantic"]["incorrect_claim_rate"] == .5
    assert result["candidate"]["semantic"]["non_entailing_citation_rate"] == .5
    assert result["candidate"]["usage"]["observed_input_tokens"] == 500
    assert result["candidate"]["usage"]["observed_requests"] == 4
    assert result["candidate"]["usage"]["cost"] is None
    assert result["candidate"]["latency_ms"]["p50"] == 300
    assert result["resource_differences"]["input_tokens"] == 100
    assert result["resource_differences"]["latency_ms_p50"] == 50
    assert result["resource_differences"]["requests"] == 0
    assert result["comparability_checks"]["passed"] is True
    assert result["metric_scope"]["human_quality_approval"] is False
    assert any("Agent semantic review" in text for text in result["limitations"])


def test_new_source_prompt_and_selected_historical_parent_configuration_are_allowed():
    before, after = report_fixture(), report_fixture()
    update_config(before, retrieval_modes=["bm25", "dense", "hybrid"], split="all", case_ids=[])
    update_config(after, prompt_version="after", case_ids=["case-0", "case-1", "case-2", "case-3"],
                  order_seed=42, stop_after_failures=2)
    after["source_sha256"]["workflow.py"] = "b" * 64
    before["provenance"] = {"historical_rescore_only": True, "generation_calls_for_this_artifact": 0}
    result = compare(before, after)
    assert result["comparability_checks"]["actual_planned_retrieval_modes"] == ["bm25"]
    assert result["comparability_checks"]["source_sha256_changed"] is True
    assert result["metric_scope"]["design"] == "historical_paired_diagnosis"
    assert result["baseline"]["usage"]["new_generation_usage"]["input_tokens"] == 0
    assert result["baseline"]["usage"]["new_generation_usage"]["requests"] == 0
    assert result["baseline"]["usage"]["observed_input_tokens"] == 400
    assert result["baseline"]["latency_ms"]["measurement_scope"] == "reused_historical_generation"
    assert result["candidate"]["usage"]["new_generation_usage"]["input_tokens"] == 400
    assert result["metric_scope"]["comparison_itself_new_generation_calls"] == 0


@pytest.mark.parametrize("field,value", [
    ("question", "A different question"), ("mode", "actions"), ("group_id", "unrelated-group"),
    ("source_meeting_id", "different-meeting"), ("split", "test"),
    ("repetition", 2), ("case_id", "unpaired-case"),
    ("expected", {"type": "answer", "required_facts": ["A looser fact."], "gold_quotes": []}),
])
def test_rejects_pair_input_or_rubric_changes_even_when_dataset_hash_claim_is_same(field, value):
    before, after = report_fixture(), report_fixture()
    update_row_and_plan(after, field, value)
    with pytest.raises(ValueError, match="Paired input mismatch|identical planned"):
        compare(before, after)


def test_rejects_changed_dataset():
    before, after = report_fixture(), report_fixture()
    after["dataset_sha256"] = "e" * 64
    with pytest.raises(ValueError, match="same dataset SHA"):
        compare(before, after)


@pytest.mark.parametrize("field,value", [
    ("provider", "other"), ("model", "larger-model"), ("provider_endpoint", "https://elsewhere.invalid"),
    ("thinking", "disabled"), ("reasoning_effort", "low"), ("max_output_tokens", 16384),
    ("max_context_chars", 12000), ("llm_timeout_seconds", 120), ("retrieval_candidates", 40),
    ("retrieval_fallback", True), ("fake", True), ("new_unrecognized_parameter", 3),
])
def test_rejects_changed_generation_and_budget_or_unrecognized_parameters(field, value):
    before, after = report_fixture(), report_fixture()
    update_config(after, **{field: value})
    with pytest.raises(ValueError, match="configuration|thinking"):
        compare(before, after)


def test_rejects_missing_critical_parameters_even_in_both_reports():
    before, after = report_fixture(), report_fixture()
    for report in [before, after]:
        del report["configuration"]["max_output_tokens"]
        update_config(report)
    with pytest.raises(ValueError, match="Missing critical"):
        compare(before, after)


def test_rejects_configuration_not_matching_frozen_hash():
    before, after = report_fixture(), report_fixture()
    after["configuration"]["prompt_version"] = "changed-without-rehash"
    with pytest.raises(ValueError, match="Configuration SHA"):
        compare(before, after)


@pytest.mark.parametrize("target,field,value", [
    ("row", "fallback", True), ("row", "actual_retrieval_mode", "dense"),
    ("diagnostics", "fallback", True), ("diagnostics", "actual_mode", "dense"),
    ("diagnostics", "requested_mode", "dense"),
])
def test_rejects_fallback_or_actual_retrieval_mismatch(target, field, value):
    before, after = report_fixture(), report_fixture()
    row = after["cases"][0]
    subject = row if target == "row" else row["result"]["retrieval_diagnostics"]
    subject[field] = value
    with pytest.raises(ValueError, match="without fallback"):
        compare(before, after)


def test_rejects_different_actual_planned_retrieval_condition():
    before, after = report_fixture(), report_fixture()
    update_config(after, retrieval_modes=["dense"])
    for index, row in enumerate(after["cases"]):
        update_row_and_plan(after, "retrieval_mode", "dense", index)
        row["actual_retrieval_mode"] = "dense"
        row["result"]["retrieval_diagnostics"].update(requested_mode="dense", actual_mode="dense")
    with pytest.raises(ValueError, match="identical planned"):
        compare(before, after)


def test_rejects_duplicate_case_condition_despite_unique_evaluation_ids():
    before, after = report_fixture(), report_fixture()
    update_row_and_plan(after, "case_id", "case-0", 1)
    with pytest.raises(ValueError, match="Duplicate case"):
        compare(before, after)


@pytest.mark.parametrize("mutation", ["missing_output", "not_complete", "no_plans", "no_draft"])
def test_partial_reports_cannot_hide_cases_to_create_a_gain(mutation):
    before, after = report_fixture(), report_fixture()
    if mutation == "missing_output":
        after["cases"].pop()
    elif mutation == "not_complete":
        after["complete"] = False
    elif mutation == "no_plans":
        after["planned_evaluations"] = []
    elif mutation == "no_draft":
        after["cases"][0]["result"].pop("draft")
    with pytest.raises(ValueError, match="every planned|planned output"):
        compare(before, after)


@pytest.mark.parametrize("review_problem", ["missing", "unassessable", "wrong_type", "stale", "untrusted"])
def test_every_review_must_be_assessable_current_bound_and_of_requested_type(review_problem):
    before, after = report_fixture(), report_fixture()
    old_reviews, new_reviews = annotations(before), annotations(after)
    if review_problem == "missing":
        new_reviews.pop()
    elif review_problem == "unassessable":
        new_reviews = annotations(after, unassessable=True)
    elif review_problem == "wrong_type":
        new_reviews = annotations(after, reviewer_type="human")
    elif review_problem == "stale":
        after["cases"][0]["result"]["draft"]["answer"][0]["text"] = "Someone else owns the work."
    elif review_problem == "untrusted":
        new_reviews[0]["source_reviewer_type"] = "human"
    with pytest.raises(ValueError, match="assessable review|stale|provenance"):
        compare_evaluations(before, after, old_reviews, new_reviews)


def test_semantic_full_cannot_hide_nonverbatim_citation_hard_failure():
    before, after = report_fixture(), report_fixture()
    after["cases"][0]["result"]["draft"]["answer"][0]["citations"][0]["quote"] = "Invented quote"
    result = compare(before, after)
    assert result["candidate"]["semantic"]["full_runs"] == 4
    assert result["candidate"]["complete_task_runs"] == 3
    assert result["changes"]["regressed"] == ["case-0"]
    assert "schema_and_citation_contract" in result["changes"]["paired_runs"][0]["candidate_issues"]["failed_hard_contracts"]


def test_missing_audit_proof_does_not_become_a_success_from_full_review():
    before, after = report_fixture(), report_fixture()
    after["cases"][0]["audit"]["checks"].pop("no_execution_before_approval")
    result = compare(before, after)
    assert result["candidate"]["complete_task_runs"] == 3
    assert result["changes"]["regressed"] == ["case-0"]


def recorded_failure(report, *, before_retrieval=False, result_none=False):
    """Match runner failures: saved error plus partial result, possibly before retrieval."""
    row = report["cases"][0]
    row.update(status="failed", error={"code": "WORKFLOW_EXECUTION_FAILED", "retryable": True})
    row["result"].pop("draft")
    row["result"]["plan"] = {"queries": [row["question"]]}
    row["audit"]["checks"].update(run_did_not_fail=False, answer_returned=False)
    row["audit"]["automatic_passed"] = False
    if before_retrieval:
        row["error"] = {"code": "EVALUATION_INFRASTRUCTURE_FAILED", "error_class": "ConnectionError"}
        row["actual_retrieval_mode"] = None
        row["result"].pop("retrieval_diagnostics")
        row["result"].pop("evidence")
    if result_none:
        row["result"] = None
    return row


def failure_reviews(report):
    reviews = annotations(report, [row["status"] != "failed" for row in report["cases"]])
    for row, review in zip(report["cases"], reviews, strict=True):
        if row["status"] == "failed":
            review.update(overall="fail", status_appropriate=False,
                          reason="Recorded terminal failure produced no delivered answer.")
    return reviews


def test_recorded_failure_without_draft_remains_in_all_twelve_paired_denominators():
    before, after = report_fixture(12), report_fixture(12)
    recorded_failure(after)
    baseline_reviews, candidate_reviews = failure_reviews(before), failure_reviews(after)
    result = compare_evaluations(before, after, baseline_reviews, candidate_reviews, iterations=200)
    assert result["metric_scope"]["paired_runs"] == 12
    assert result["candidate"]["planned_runs"] == result["candidate"]["observed_runs"] == 12
    assert result["candidate"]["failed_runs"] == 1
    assert result["candidate"]["missing_runs"] == 0
    assert result["candidate"]["complete_task_runs"] == 11
    assert result["candidate"]["complete_task_rate"] == 11 / 12
    assert result["complete_task_rate_difference"] == pytest.approx(-1 / 12)
    assert result["changes"]["regressed"] == ["case-0"]
    pair = result["changes"]["paired_runs"][0]
    assert pair["candidate_passed"] is False
    assert pair["candidate_retrieval_status"] == "executed_as_requested"
    assert pair["candidate_issues"]["terminal_status"] == "failed"
    assert pair["candidate_issues"]["error"]["code"] == "WORKFLOW_EXECUTION_FAILED"
    assert result["comparability_checks"]["all_planned_outputs_present"] is False
    assert result["comparability_checks"]["all_planned_terminal_records_present"] is True
    assert result["comparability_checks"]["same_actual_retrieval_without_fallback"] is True
    assert result["meeting_group_bootstrap"]["paired_runs"] == 12
    # The same recorded failure is also retained when it is on the baseline side.
    reverse = compare_evaluations(after, before, candidate_reviews, baseline_reviews, iterations=200)
    assert reverse["changes"]["resolved"] == ["case-0"]
    assert reverse["complete_task_rate_difference"] == pytest.approx(1 / 12)


@pytest.mark.parametrize("result_none", [False, True])
def test_failure_before_retrieval_is_retained_without_claiming_retrieval_execution(result_none):
    before, after = report_fixture(), report_fixture()
    recorded_failure(after, before_retrieval=True, result_none=result_none)
    result = compare_evaluations(before, after, failure_reviews(before), failure_reviews(after), iterations=200)
    assert result["candidate"]["planned_runs"] == 4
    assert result["candidate"]["failed_runs"] == 1
    assert result["candidate"]["complete_task_rate"] == .75
    assert result["complete_task_rate_difference"] == -.25
    assert result["changes"]["regressed"] == ["case-0"]
    assert result["changes"]["paired_runs"][0]["candidate_retrieval_status"] == "not_executed_due_to_failure"
    checks = result["comparability_checks"]
    assert checks["passed"] is True
    assert checks["same_actual_retrieval_without_fallback"] is False
    assert checks["executed_retrieval_matches_requested_without_fallback"] is True
    assert checks["not_executed_due_to_failure"] == {"baseline": [], "candidate": ["run-0"]}
    assert checks["paired_planned_retrieval_modes"] == ["bm25"]
    assert after["cases"][0]["actual_retrieval_mode"] is None
    assert after["cases"][0]["result"] is None if result_none else "draft" not in after["cases"][0]["result"]


@pytest.mark.parametrize("error", [None, "", "   ", {}, {"code": ""}, {"retryable": True}])
def test_no_draft_failure_requires_explicit_error_evidence(error):
    before, after = report_fixture(), report_fixture()
    row = recorded_failure(after)
    row["error"] = error
    with pytest.raises(ValueError, match="output for every planned run"):
        compare_evaluations(before, after, failure_reviews(before), failure_reviews(after))


@pytest.mark.parametrize("status", ["completed", "running", "needs_review", "insufficient_evidence"])
def test_error_field_alone_cannot_excuse_missing_output_in_nonfailed_status(status):
    before, after = report_fixture(), report_fixture()
    row = recorded_failure(after)
    row["status"] = status
    with pytest.raises(ValueError, match="output for every planned run"):
        compare(before, after, passing_after=[False, True, True, True])


@pytest.mark.parametrize("location,field,value", [
    ("row", "actual_retrieval_mode", "dense"), ("row", "fallback", True),
    ("row", "fallback", None), ("diagnostics", "actual_mode", "dense"),
    ("diagnostics", "requested_mode", "dense"), ("diagnostics", "fallback", True),
    ("diagnostics", "fallback", None),
])
def test_terminal_failure_never_excuses_fallback_or_conflicting_actual_condition(location, field, value):
    before, after = report_fixture(), report_fixture()
    row = recorded_failure(after, before_retrieval=True)
    subject = row if location == "row" else row["result"].setdefault("retrieval_diagnostics", {})
    subject[field] = value
    with pytest.raises(ValueError, match="without fallback"):
        compare_evaluations(before, after, failure_reviews(before), failure_reviews(after))


def test_recorded_failure_with_full_review_can_never_be_promoted_to_task_success():
    before, after = report_fixture(), report_fixture()
    recorded_failure(after)
    result = compare(before, after)
    assert result["candidate"]["semantic"]["full_runs"] == 4
    assert result["candidate"]["complete_task_runs"] == 3
    assert result["changes"]["regressed"] == ["case-0"]


def test_cluster_bootstrap_retains_correlated_rows_and_is_reproducible():
    before, after = report_fixture(), report_fixture()
    # Entire first group improves; entire second group worsens. Sampling rows
    # individually would understate the uncertainty from just two groups.
    result = compare(before, after, [False, False, True, True], [True, True, False, False], seed=17)
    bootstrap = result["meeting_group_bootstrap"]
    assert bootstrap["ci95"] == [-1, 1]
    assert bootstrap["estimate"] == 0
    assert bootstrap["meeting_groups"] == 2
    assert bootstrap["resampling_unit"] == "related_meeting_group"
    assert bootstrap == compare(before, after, [False, False, True, True], [True, True, False, False], seed=17)["meeting_group_bootstrap"]


def test_one_meeting_group_keeps_point_estimate_but_does_not_claim_interval():
    before, after = report_fixture(2), report_fixture(2)
    result = compare(before, after, [False, False], [True, True])
    assert result["complete_task_rate_difference"] == 1
    assert result["meeting_group_bootstrap"]["ci95"] is None
    assert result["meeting_group_bootstrap"]["status"] == "insufficient_meeting_groups"


def test_repetitions_have_disjoint_case_lists_and_explicit_run_transitions():
    before, after = report_fixture(), report_fixture()
    for report in [before, after]:
        update_row_and_plan(report, "case_id", "case-0", 1)
        update_row_and_plan(report, "repetition", 2, 1)
    result = compare(before, after, [True, False, True, True], [False, True, True, True])
    assert result["changes"]["still_failed"] == ["case-0"]
    assert result["changes"]["resolved"] == []
    assert result["changes"]["regressed"] == []
    assert result["changes"]["paired_run_counts"]["resolved"] == 1
    assert result["changes"]["paired_run_counts"]["regressed"] == 1


def test_missing_resource_observations_are_unknown_never_inferred_zero_or_cost():
    before, after = report_fixture(), report_fixture()
    after["cases"][0]["result"]["usage"] = []
    after["cases"][1].pop("latency_ms")
    result = compare(before, after)
    assert result["candidate"]["usage"]["complete"] is False
    assert result["candidate"]["usage"]["unknown_usage_runs"] == 1
    assert result["candidate"]["usage"]["observed_input_tokens"] == 300
    assert result["candidate"]["usage"]["new_generation_usage"]["complete"] is False
    assert result["candidate"]["usage"]["cost"] is None
    assert result["candidate"]["latency_ms"]["missing_runs"] == 1
    assert result["resource_differences"]["input_tokens"] is None
    assert result["resource_differences"]["requests"] is None
    assert result["resource_differences"]["latency_ms_p50"] is None
    assert result["candidate"]["complete_task_runs"] == 4


@pytest.mark.parametrize("latency_scope", [None, "index building plus workflow"])
def test_different_or_missing_timing_scope_does_not_become_a_latency_improvement(latency_scope):
    before, after = report_fixture(), report_fixture()
    after["cases"][0]["latency_scope"] = latency_scope
    result = compare(before, after)
    assert result["candidate"]["latency_ms"]["p50"] == 250
    assert result["metric_scope"]["same_explicit_latency_scope"] is False
    assert result["resource_differences"]["latency_ms_p50"] is None
    assert result["candidate"]["complete_task_runs"] == 4


def test_unknown_token_counts_do_not_remove_known_records_or_invent_prices():
    before, after = report_fixture(), report_fixture()
    after["cases"][0]["result"]["usage"][0].update(input_tokens=None, unknown_usage=True)
    result = compare(before, after)
    assert result["candidate"]["usage"]["observed_input_tokens"] == 300
    assert result["candidate"]["usage"]["complete"] is False
    assert result["candidate"]["usage"]["cost_status"] == "unknown_no_verified_price_schedule"


def test_historical_rescore_must_explicitly_declare_no_new_calls():
    before, after = report_fixture(), report_fixture()
    before["provenance"] = {"historical_rescore_only": True, "generation_calls_for_this_artifact": 4}
    with pytest.raises(ValueError, match="zero new generation calls"):
        compare(before, after)


def test_human_reviews_are_reported_as_human_without_automatic_approval():
    before, after = report_fixture(), report_fixture()
    result = compare_evaluations(before, after, annotations(before, reviewer_type="human"),
                                annotations(after, reviewer_type="human"), reviewer_type="human", iterations=100)
    assert result["reviewer_type"] == "human"
    assert result["metric_scope"]["human_quality_approval"] is False
    assert result["candidate"]["complete_task_rate"] == 1


@pytest.mark.parametrize("kwargs", [{"iterations": 0}, {"iterations": 1.1}, {"seed": True}, {"reviewer_type": "automatic"}])
def test_invalid_options_are_rejected(kwargs):
    report = report_fixture()
    with pytest.raises(ValueError):
        compare_evaluations(report, report, annotations(report), annotations(report), **kwargs)


def test_cli_writes_archive_compatible_json_and_refuses_overwrite_or_bad_pair(tmp_path):
    module_path = Path(__file__).parents[1] / "scripts" / "compare_evaluations.py"
    spec = importlib.util.spec_from_file_location("compare_evaluations_cli", module_path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    before, after = report_fixture(), report_fixture()
    values = {"baseline": before, "candidate": after,
              "baseline-annotations": annotations(before), "candidate-annotations": annotations(after)}
    arguments = []
    for name, value in values.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(value))
        arguments.extend([f"--{name}", str(path)])
    output = tmp_path / "comparison.json"
    arguments.extend(["--output", str(output), "--iterations", "100"])
    assert cli.main(arguments) == 0
    saved = output.read_bytes()
    assert json.loads(saved)["kind"] == "paired_evaluation_comparison"
    with pytest.raises(SystemExit) as exc:
        cli.main(arguments)
    assert exc.value.code == 2
    assert output.read_bytes() == saved
    # A fresh output name must remain absent if comparability validation fails.
    wrong_report = copy.deepcopy(after)
    wrong_report["dataset_sha256"] = "c" * 64
    (tmp_path / "candidate.json").write_text(json.dumps(wrong_report))
    (tmp_path / "candidate-annotations.json").write_text(json.dumps(annotations(wrong_report)))
    arguments[arguments.index(str(output))] = str(tmp_path / "rejected.json")
    with pytest.raises(SystemExit):
        cli.main(arguments)
    assert not (tmp_path / "rejected.json").exists()
