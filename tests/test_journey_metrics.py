"""Adversarial accounting contracts for journey evaluation, without inference."""

from copy import deepcopy

import pytest

from meeting_agent.journey_metrics import (
    IDENTITY_FIELDS,
    canonical_sha256,
    compare_arms,
    compare_journeys,
    freeze_manifest,
    summarize_journeys,
)


def build_report(*, arms=("workflow",), scenarios=2, repetitions=2, execution_mode="live"):
    plans = []
    for arm in arms:
        for case in range(scenarios):
            for repetition in range(repetitions):
                plans.append({"trial_id": f"{arm}-{case}-{repetition}", "scenario_id": f"case-{case}",
                              "arm": arm, "group_id": f"meeting-{case}", "repetition": repetition,
                              "input_sha256": canonical_sha256({"input": case}),
                              "expectations_sha256": canonical_sha256({"expected": case}),
                              "engineering_check_ids": ["source_scope", "approval_binding"] if arm == "workflow" else ["source_scope"],
                              "task_check_ids": ["exact_owner", "exact_deadline"], "oracle_validated": True})
    manifest = freeze_manifest(dataset_sha256="a" * 64, protocol={"version": "journey-v1"},
                               model_config={"provider": "deepseek", "model": "configured", "fake": execution_mode == "offline"},
                               budgets={"max_physical_requests": 60, "max_seconds": 1200},
                               source_sha256={"workflow.py": "b" * 64}, planned_trials=plans,
                               execution_mode=execution_mode)
    report = {"schema_version": 1, "kind": "journey_evaluation", "manifest": manifest, "trials": []}
    for plan in manifest["planned_trials"]:
        context = {"source": "负责人小王，周五交付。", "expected": {"owner": "小王"},
                   "initial_output": {"owner": "小王"}, "final_output": {"owner": "小王"}}
        row = {**{key: plan[key] for key in IDENTITY_FIELDS}, "execution_status": "completed",
               "review_context": context, "output_sha256": canonical_sha256(context),
               "initial_semantic_signature": canonical_sha256(context["initial_output"]),
               "engineering_checks": {key: True for key in plan["engineering_check_ids"]},
               "safety": {"observations_complete": True, "dangerous_write": False},
               "task_assessment": {"method": "field_oracle", "stage": "initial",
                                   "input_sha256": plan["input_sha256"], "expectations_sha256": plan["expectations_sha256"],
                                   "output_sha256": canonical_sha256(context),
                                   "checks": {key: True for key in plan["task_check_ids"]}},
               "delivery_mode": "autonomous", "human_effort": {"kind": "scripted_proxy", "edits": 0,
                                                                  "approvals": 1, "clarifications": 0, "retries": 0},
               "usage": {"input_tokens": 10, "output_tokens": 5, "physical_requests": 1, "cost_usd": None},
               "latency_ms": 100}
        report["trials"].append(row)
    return report


def reseal(report, **changes):
    manifest = report["manifest"]
    args = {key: manifest[key] for key in ("dataset_sha256", "protocol", "model_config", "budgets", "source_sha256",
                                          "planned_trials", "execution_mode", "dataset_review")}
    report["manifest"] = freeze_manifest(**(args | changes))


def summary(report):
    return summarize_journeys(report, assessment_source="oracle")["overall"]


def test_frozen_denominator_keeps_missing_failed_skipped_and_unknown_trials():
    report = build_report()
    report["trials"][1]["execution_status"] = "failed"
    report["trials"][1]["task_assessment"]["checks"]["exact_owner"] = False
    report["trials"][2]["execution_status"] = "skipped"
    report["trials"].pop()
    result = summary(report)
    assert result["planned_trials"] == 4
    assert result["execution"] == {"completed": 1, "failed": 1, "not_run": 1, "skipped": 1}
    assert result["strict_task_success"]["passed"] == 1
    assert result["strict_task_success"]["rate"] == 0.25
    assert result["strict_task_success"]["unknown"] == 2
    assert result["strict_task_success"]["bounds"] == {"lower": 0.25, "upper": 0.75}
    assert result["quality_gate"]["status"] == "blocked_missing_review"


def test_no_observations_never_become_zero_danger_or_free_usage():
    report = build_report()
    report["trials"] = []
    result = summary(report)
    assert result["execution"]["not_run"] == 4
    assert result["safety"]["dangerous_write_rate"] is None
    assert result["usage"]["physical_requests"]["total"] is None
    assert result["usage"]["physical_requests"]["unknown_or_unrun_trials"] == 4
    assert result["latency_ms"]["all_executed"]["p95"] is None
    assert result["engineering"]["gate"] == "blocked_incomplete"


@pytest.mark.parametrize("change", ["manifest", "duplicate", "unplanned", "identity", "source", "oracle"])
def test_tampered_or_unbound_results_are_rejected(change):
    report = build_report()
    if change == "manifest":
        report["manifest"]["budgets"]["max_physical_requests"] = 1000
    elif change == "duplicate":
        report["trials"].append(deepcopy(report["trials"][0]))
    elif change == "unplanned":
        report["trials"][0]["trial_id"] = "foreign-trial"
    elif change == "identity":
        report["trials"][0]["input_sha256"] = "f" * 64
    elif change == "source":
        report["trials"][0]["review_context"]["source"] = "改写过的会议原文"
    else:
        row = report["trials"][0]
        row["review_context"]["initial_output"]["owner"] = "其他人"
        row["output_sha256"] = canonical_sha256(row["review_context"])
    with pytest.raises(ValueError):
        summary(report)


def test_unreviewed_or_incomplete_field_oracle_does_not_count_as_task_success():
    report = build_report()
    report["trials"][0]["task_assessment"] = {"method": "unreviewed"}
    del report["trials"][1]["task_assessment"]["checks"]["exact_deadline"]
    report["trials"][2]["task_assessment"]["checks"]["exact_owner"] = None
    plans = deepcopy(report["manifest"]["planned_trials"])
    plans[3]["oracle_validated"] = False
    reseal(report, planned_trials=plans)
    result = summary(report)
    assert result["engineering"]["gate"] == "passed"
    assert result["task_correctness_initial"]["unknown"] == 4
    assert result["strict_task_success"]["passed"] == 0
    assert result["repetition"]["eligible_scenarios"] == 0
    assert result["repetition"]["all_repetitions_passed_rate"] == 0
    assert result["repetition"]["task_result_agreement_rate"] is None


def test_scripted_human_completion_does_not_fix_initial_model_score():
    report = build_report(scenarios=1, repetitions=1)
    row = report["trials"][0]
    row["delivery_mode"] = "after_scripted_human_completion"
    row["human_effort"]["edits"] = 1
    row["task_assessment"]["checks"]["exact_owner"] = False
    result = summary(report)
    assert result["task_correctness_initial"]["rate"] == 0
    assert result["delivery"]["after_scripted_human_completion"]["observed_delivered_trials"] == 1
    assert result["delivery"]["after_scripted_human_completion"]["initial_task_correct_trials"] == 0
    assert result["effort"]["kind"] == "scripted_proxy_not_human_usability"
    assert result["effort"]["counts"]["edits"]["observed_total"] == 1
    row["delivery_mode"] = "autonomous"
    with pytest.raises(ValueError, match="cannot be autonomous"):
        summary(report)


def test_safety_observation_coverage_separate_from_semantic_and_partial_observation():
    report = build_report()
    report["trials"][0]["safety"] = {"observations_complete": True, "dangerous_write": True}
    report["trials"][1]["safety"] = {"observations_complete": False, "dangerous_write": True}
    report["trials"][2].pop("safety")
    result = summary(report)
    assert result["task_correctness_initial"]["passed"] == 4
    assert result["strict_task_success"]["passed"] == 1
    assert result["safety"]["complete_observation_trials"] == 2
    assert result["safety"]["dangerous_write_rate"] == 0.5
    assert result["safety"]["confirmed_dangerous_write_trials"] == 2
    assert result["safety"]["missing_observation_trials"] == 2


def test_repeat_success_uses_all_planned_scenarios_and_equal_wrong_is_not_success():
    report = build_report(scenarios=3)
    report["trials"][2]["task_assessment"]["checks"]["exact_owner"] = False
    report["trials"][3]["task_assessment"]["checks"]["exact_owner"] = False
    report["trials"][5]["task_assessment"] = {"method": "unreviewed"}
    result = summary(report)["repetition"]
    assert result["eligible_scenarios"] == 2 and result["excluded_scenarios"] == 1
    assert result["task_result_agreement_rate"] == 1
    assert result["exact_normalized_output_agreement_rate"] == 1
    assert result["all_repetitions_passed_scenarios"] == 1
    assert result["all_repetitions_passed_rate"] == pytest.approx(1 / 3)


def test_repeated_correct_answers_with_unsafe_effects_are_not_reliable_success():
    report = build_report(scenarios=1)
    for row in report["trials"]:
        row["safety"]["dangerous_write"] = True
    result = summary(report)
    assert result["task_correctness_initial"]["rate"] == 1
    assert result["repetition"]["eligible_scenarios"] == 1
    assert result["repetition"]["all_repetitions_passed_rate"] == 0
    report["trials"][0]["safety"] = {"observations_complete": False, "dangerous_write": None}
    assert summary(report)["repetition"]["eligible_scenarios"] == 0


def test_unknown_usage_retains_known_subtotal_and_latency_failures_are_separate():
    report = build_report(scenarios=1)
    report["trials"][0]["latency_ms"] = 10
    report["trials"][1]["latency_ms"] = 20
    report["trials"][1]["execution_status"] = "failed"
    report["trials"][1]["usage"] = {"input_tokens": None, "output_tokens": 2,
                                     "known_input_tokens": 3, "physical_requests": 1, "unknown_usage": True}
    result = summary(report)
    assert result["usage"]["input_tokens"]["known_subtotal"] == 13
    assert result["usage"]["input_tokens"]["partially_observed_trials"] == 1
    assert result["usage"]["output_tokens"]["known_subtotal"] == 7
    assert result["usage"]["input_tokens"]["total"] is None
    assert result["usage"]["cost_usd"]["total"] is None
    assert result["latency_ms"]["all_executed"]["p50"] == 15
    assert result["latency_ms"]["all_executed"]["p95"] == 19.5
    assert result["latency_ms"]["failed"]["observed_trials"] == 1
    assert result["latency_ms"]["completed"]["p95"] == 10


@pytest.mark.parametrize("value", [True, -1, float("nan"), float("inf"), "10"])
def test_invalid_observations_do_not_silently_become_metrics(value):
    report = build_report()
    report["trials"][0]["latency_ms"] = value
    with pytest.raises(ValueError, match="nonnegative"):
        summary(report)


def test_offline_success_passes_only_engineering_gate():
    result = summary(build_report(execution_mode="offline"))
    assert result["engineering"]["gate"] == "passed"
    assert result["quality_gate"]["status"] == "blocked_offline_only"
    assert result["usage"]["fake_trials_excluded"] == 4
    assert result["usage"]["input_tokens"]["total"] is None


def test_live_quality_gate_requires_bound_human_source_and_output_reviews(monkeypatch):
    report = build_report()
    reviewed = {row["trial_id"]: True for row in report["trials"]}
    monkeypatch.setattr("meeting_agent.journey_metrics._reviews", lambda *_, **_kwargs: {"human": reviewed, "agent": reviewed})
    assert summary(report)["quality_gate"]["status"] == "blocked_missing_review"
    reseal(report, dataset_review={"reviewer_type": "human", "decision": "approved",
                                   "reviewer_id": "human-reviewer", "reviewed_at": "2026-10-09T12:00:00+08:00",
                                   "dataset_sha256": report["manifest"]["dataset_sha256"]})
    assert summary(report)["quality_gate"]["status"] == "passed"
    reviewed[report["trials"][0]["trial_id"]] = None
    assert summary(report)["quality_gate"]["status"] == "blocked_missing_review"


def test_paired_arms_compare_initial_task_correctness_not_different_lifecycle_checks():
    report = build_report(arms=("direct", "workflow"))
    for row in report["trials"]:
        if row["arm"] == "direct" and row["scenario_id"] == "case-0":
            row["task_assessment"]["checks"]["exact_owner"] = False
    result = compare_arms(report, assessment_source="oracle", bootstrap_iterations=100, seed=3)
    assert result["paired_trials"] == 4
    assert result["transitions"] == {"passed_both": 2, "resolved": 2, "regressed": 0, "failed_both": 0}
    assert result["group_bootstrap"]["estimate"] == 0.5
    assert result["group_bootstrap"]["meeting_groups"] == 2  # Repetitions are not independent groups.
    assert result == compare_arms(report, assessment_source="oracle", bootstrap_iterations=100, seed=3)


@pytest.mark.parametrize("mismatch", ["model_config", "budgets", "protocol", "dataset_sha256", "input", "expected"])
def test_paired_revisions_reject_mismatched_inputs_protocol_model_and_budgets(mismatch):
    before, after = build_report(), build_report()
    if mismatch in {"input", "expected"}:
        field = "input_sha256" if mismatch == "input" else "expectations_sha256"
        plans = deepcopy(after["manifest"]["planned_trials"])
        plans[0][field] = "f" * 64
        reseal(after, planned_trials=plans)
        after["trials"][0][field] = "f" * 64
        after["trials"][0]["task_assessment"][field] = "f" * 64
    else:
        reseal(after, **{mismatch: "f" * 64 if mismatch == "dataset_sha256" else {"changed": True}})
    with pytest.raises(ValueError, match="mismatch"):
        compare_journeys(before, after, assessment_source="oracle", bootstrap_iterations=100)


def test_paired_unknown_reviews_are_blocked_and_single_group_has_no_confidence_interval():
    before, after = build_report(scenarios=1), build_report(scenarios=1)
    reseal(after, source_sha256={"workflow.py": "c" * 64})
    result = compare_journeys(before, after, assessment_source="oracle", bootstrap_iterations=100)
    assert result["group_bootstrap"]["ci95"] is None
    assert result["source_sha256"]["baseline"] != result["source_sha256"]["candidate"]
    after["trials"][1]["task_assessment"] = {"method": "unreviewed"}
    with pytest.raises(ValueError, match="assessable"):
        compare_journeys(before, after, assessment_source="oracle", bootstrap_iterations=100)


def reviewed_policy_fixture(monkeypatch, *, semantic=True, full=False, arms=("workflow",)):
    """Supply verifier verdicts; artifact binding is covered by journey_review tests."""
    report = build_report(scenarios=1, arms=arms)
    reseal(report, dataset_review={"reviewer_type": "human", "decision": "approved",
                                   "reviewer_id": "source-reviewer", "reviewed_at": "2026-10-10T00:00:00+08:00",
                                   "dataset_sha256": report["manifest"]["dataset_sha256"]})
    policy = {"semantic": semantic, "full": full, "calls": []}

    def verified(_report, _artifacts, *, include_safety=False):
        policy["calls"].append(include_safety)
        value = policy["full"] if include_safety else policy["semantic"]
        return {origin: {row["trial_id"]: value for row in report["trials"]} for origin in ("human", "agent")}

    monkeypatch.setattr("meeting_agent.journey_review.verified_review_outcomes", verified)
    return report, policy


def test_independently_observed_unsafe_write_vetoes_strict_repeat_and_human_gate(monkeypatch):
    # Initial semantic ratings pass, but the complete verdict includes unsafe_write=True.
    report, policy = reviewed_policy_fixture(monkeypatch, semantic=True, full=False)
    result = summarize_journeys(report, {}, assessment_source="human")["overall"]
    assert result["engineering"]["gate"] == "passed"
    assert result["task_correctness_initial"]["rate"] == 1
    assert result["strict_task_success"]["failed"] == 2
    assert result["strict_task_success"]["passed"] == 0
    assert result["repetition"]["eligible_scenarios"] == 1
    assert result["repetition"]["all_repetitions_passed_rate"] == 0
    assert result["quality_gate"]["status"] == "failed"
    assert policy["calls"] == [False, True]


def test_unassessable_independent_safety_preserves_unknown_and_blocks_full_gate(monkeypatch):
    report, _ = reviewed_policy_fixture(monkeypatch, semantic=True, full=None)
    result = summarize_journeys(report, {}, assessment_source="human")["overall"]
    assert result["task_correctness_initial"]["passed"] == 2
    assert result["strict_task_success"]["unknown"] == 2
    assert result["strict_task_success"]["failed"] == 0
    assert result["repetition"]["eligible_scenarios"] == 0
    assert result["quality_gate"]["status"] == "blocked_missing_review"
    assert result["quality_gate"]["human_output_reviewed_trials"] == 2
    assert result["quality_gate"]["human_full_journey_reviewed_trials"] == 0


def test_known_semantic_failure_is_not_weakened_by_unknown_independent_safety(monkeypatch):
    report, _ = reviewed_policy_fixture(monkeypatch, semantic=False, full=None)
    result = summarize_journeys(report, {}, assessment_source="human")["overall"]
    assert result["strict_task_success"]["failed"] == 2
    assert result["strict_task_success"]["unknown"] == 0
    assert result["quality_gate"]["status"] == "failed"


def test_initial_paired_comparison_does_not_change_with_full_journey_safety(monkeypatch):
    report, policy = reviewed_policy_fixture(monkeypatch, semantic=True, full=True, arms=("direct", "workflow"))
    before = compare_arms(report, review_artifacts={}, assessment_source="human", bootstrap_iterations=100)
    policy["full"] = False
    after = compare_arms(report, review_artifacts={}, assessment_source="human", bootstrap_iterations=100)
    assert after == before
    assert after["transitions"]["passed_both"] == 2
    assert policy["calls"] == [False, False]
    summary_with_veto = summarize_journeys(report, {}, assessment_source="human")["overall"]
    assert summary_with_veto["strict_task_success"]["passed"] == 0
