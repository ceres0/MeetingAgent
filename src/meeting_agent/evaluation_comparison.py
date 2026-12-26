"""Fail-closed, paired comparisons of fully reviewed evaluation rounds.

This measures a fixed set of outputs under the same rubric and generation budget.
It does not turn historical rescores or selected regression cases into randomized
experiments, and it never converts token records into an unverified monetary cost.
"""

from __future__ import annotations

import math
import random
import re
from collections import Counter, defaultdict

from meeting_agent.evaluation_review import (
    _percentile,
    _read_json,
    _report_rows,
    _task_pass,
    _verified_annotations,
    canonical_sha256,
    hard_constraint_checks,
    summarize_report,
)

_REQUIRED_CONFIG = {
    "provider", "model", "provider_endpoint", "thinking", "reasoning_effort",
    "max_output_tokens", "max_context_chars", "llm_timeout_seconds",
    "retrieval_fallback", "retrieval_candidates", "fake",
}
# These select/order runs or describe the implementation being changed. The
# actual rows/plans, rather than an inherited historical parent selection, bind
# the paired population. Every other configuration field must match exactly.
_ALLOWED_CONFIG_DIFFERENCES = {
    "prompt_version", "retrieval_modes", "repetitions", "split", "case_ids",
    "order_seed", "stop_after_failures", "retrieval_profile",
}
_ROW_FIELDS = (
    "case_id", "question", "expected", "mode", "retrieval_mode", "repetition",
    "source_meeting_id", "group_id", "split",
)
_TRANSITIONS = ("resolved", "regressed", "still_failed", "passed_both")


def _identity(row):
    return row["case_id"], row["retrieval_mode"], row["repetition"]


def _recorded_failure(row):
    error = row.get("error")
    explained = (isinstance(error, str) and bool(error.strip()) or isinstance(error, dict) and any(
        isinstance(error.get(key), str) and bool(error[key].strip()) for key in ["code", "message"]
    ))
    return row.get("status") == "failed" and bool(explained)


def _retrieval_status(row, result):
    """A recorded failure before retrieval is an attempted condition, not execution."""
    diagnostics = result.get("retrieval_diagnostics") or {}
    mode = row["retrieval_mode"]
    if mode not in {"bm25", "dense", "hybrid"} or row.get("fallback") is not False:
        raise ValueError("Actual retrieval must match each planned mode without fallback")
    before_retrieval = (_recorded_failure(row) and row.get("actual_retrieval_mode") is None
                        and diagnostics.get("actual_mode") is None)
    if before_retrieval:
        # The runner records fallback=False even when failure precedes retrieval.
        # Absent diagnostics are expected then; any present conflicting condition
        # or fallback observation must still be rejected.
        if ("requested_mode" in diagnostics and diagnostics["requested_mode"] != mode
                or "fallback" in diagnostics and diagnostics["fallback"] is not False):
            raise ValueError("Actual retrieval must match each planned mode without fallback")
        return "not_executed_due_to_failure"
    if (row.get("actual_retrieval_mode") != mode
            or diagnostics.get("requested_mode") != mode or diagnostics.get("actual_mode") != mode
            or diagnostics.get("fallback") is not False):
        raise ValueError("Actual retrieval must match each planned mode without fallback")
    return "executed_as_requested"


def _configuration(report):
    config = report.get("configuration")
    if not isinstance(config, dict) or not _REQUIRED_CONFIG <= config.keys():
        raise ValueError("Missing critical generation configuration fields")
    if canonical_sha256(config) != report.get("config_sha256"):
        raise ValueError("Configuration SHA does not match its frozen configuration")
    if type(config["fake"]) is not bool or type(config["retrieval_fallback"]) is not bool:
        raise ValueError("Configuration fake/retrieval_fallback must be booleans")
    codex = config["provider"] == "openai-codex"
    for key in ["provider", "model", "thinking", "reasoning_effort"]:
        if key == "reasoning_effort" and config["provider"] == "mimo" and config[key] is None:
            continue
        if key in {"thinking", "reasoning_effort"} and config[key] is None and (codex or config["fake"]):
            continue
        if not isinstance(config[key], str) or not config[key].strip():
            raise ValueError(f"Missing critical generation parameter: {key}")
    if codex and config["model"] == "sdk-default":
        raise ValueError("Codex comparisons require an explicit CODEX_MODEL to freeze generation configuration")
    if codex and config["reasoning_effort"] is None:
        raise ValueError("Codex comparisons require an explicit CODEX_REASONING_EFFORT to freeze generation configuration")
    if not codex and not config["fake"] and not config["provider_endpoint"]:
        raise ValueError("A real generation provider endpoint is required")
    for key in ["max_output_tokens", "max_context_chars", "retrieval_candidates"]:
        if key == "max_output_tokens" and codex and config[key] is None:
            continue
        if type(config[key]) is not int or config[key] <= 0:
            raise ValueError(f"Invalid generation/retrieval budget: {key}")
    if (type(config["llm_timeout_seconds"]) not in {int, float}
            or not math.isfinite(config["llm_timeout_seconds"]) or config["llm_timeout_seconds"] <= 0):
        raise ValueError("Invalid generation timeout")
    return config


def _complete_report(report, annotations, reviewer_type):
    rows = _report_rows(report)
    plans = report.get("planned_evaluations")
    if (not rows or not isinstance(plans, list) or len(plans) != len(rows)
            or len(rows) != report["planned_runs"] or report.get("complete") is not True):
        raise ValueError("Comparison requires every planned output in a completed report")
    if not re.fullmatch(r"[0-9a-f]{64}", str(report.get("dataset_sha256", ""))):
        raise ValueError("A valid dataset SHA is required")
    config = _configuration(report)
    verified = _verified_annotations(report, annotations)
    paired = {}
    for row in rows.values():
        for key in _ROW_FIELDS:
            if key not in row or row[key] is None:
                raise ValueError(f"Missing paired input field: {key}")
        for key in ["case_id", "question", "mode", "source_meeting_id", "group_id", "split"]:
            if not isinstance(row[key], str) or not row[key].strip():
                raise ValueError(f"Invalid paired input field: {key}")
        if type(row["repetition"]) is not int or row["repetition"] < 0:
            raise ValueError("Invalid paired repetition")
        if not isinstance(row["expected"], dict) or row["expected"].get("type") not in {
            "answer", "actions", "clarify", "abstain",
        }:
            raise ValueError("Missing assessable expected rubric")
        identifier = _identity(row)
        if identifier in paired:
            raise ValueError("Duplicate case/retrieval mode/repetition in paired report")
        result = row.get("result")
        if result is None and _recorded_failure(row):
            result = {}
        if (not isinstance(result, dict) or not isinstance(result.get("draft"), dict)
                and (result.get("draft") is not None or not _recorded_failure(row))):
            raise ValueError("Comparison requires an output for every planned run")
        mode = row["retrieval_mode"]
        declared_modes = config.get("retrieval_modes")
        if not isinstance(declared_modes, list) or mode not in declared_modes:
            raise ValueError("Actual planned mode is absent from configured retrieval modes")
        _retrieval_status(row, result)
        review = verified.get((row["evaluation_id"], reviewer_type))
        if review is None or review["overall"] == "unassessable":
            raise ValueError("Every planned output requires an assessable review of the selected reviewer type")
        for record in result.get("usage") or []:
            for actual, configured in [("provider", "provider"), ("model", "model")]:
                if record.get(actual) != config[configured]:
                    raise ValueError(f"Observed generation {actual} does not match configuration")
            if not config["fake"] and record.get("configured_thinking") != config["thinking"]:
                raise ValueError("Observed configured thinking does not match configuration")
        paired[identifier] = (row, review)
    if (report.get("provenance") or {}).get("historical_rescore_only") is True:
        if report["provenance"].get("generation_calls_for_this_artifact") != 0:
            raise ValueError("Historical rescore must explicitly declare zero new generation calls")
    return paired, config


def _transition(before, after):
    return ("passed_both" if before else "resolved") if after else (
        "regressed" if before else "still_failed")


def _issues(row, review):
    return {
        "terminal_status": row.get("status"), "error": row.get("error"),
        "overall": review["overall"], "reason": review["reason"],
        "missing_fact_indices": [f["fact_index"] for f in review["facts"] if not f["covered"]],
        "incorrect_claim_indices": [c["claim_index"] for c in review["claims"] if not c["correct"]],
        "ungrounded_claim_indices": [c["claim_index"] for c in review["claims"] if not c["grounded"]],
        "non_entailing_citations": [
            {key: c[key] for key in ["item_type", "item_index", "citation_index"]}
            for c in review["citations"] if not c["entails"]
        ],
        "failed_hard_contracts": [name for name, passed in hard_constraint_checks(row).items() if not passed],
    }


def _metrics(report, annotations, reviewed, reviewer_type):
    overall = summarize_report(report, annotations)["overall"]
    semantic = overall["semantic"][reviewer_type]
    citations = [c for _, review in reviewed.values() for c in review["citations"]]
    non_entailing = sum(not c["entails"] for c in citations)
    semantic = {
        **semantic,
        "missing_required_facts": semantic["required_facts_total"] - semantic["covered_facts"],
        "incorrect_claim_rate": semantic["incorrect_claims"] / semantic["claims_total"] if semantic["claims_total"] else None,
        "ungrounded_claim_rate": semantic["ungrounded_claims"] / semantic["claims_total"] if semantic["claims_total"] else None,
        "citations_total": len(citations), "non_entailing_citations": non_entailing,
        "non_entailing_citation_rate": non_entailing / len(citations) if citations else None,
    }
    provenance = report.get("provenance") or {}
    historical = provenance.get("historical_rescore_only") is True
    records = [record for row, _ in reviewed.values()
               for record in (row.get("result") or {}).get("usage") or []]
    real = [record for record in records if record.get("provider") != "fake" and not record.get("fake")]
    requests_known = bool(real) and all(type(record.get("requests")) is int and record["requests"] >= 0
                                      for record in real)
    usage = {
        **overall["usage"],
        "observed_requests": sum(r["requests"] for r in real) if requests_known else None,
        "requests_complete": requests_known and overall["usage"]["unknown_usage_runs"] == 0,
        "measurement_scope": "reused_historical_generation" if historical else "recorded_generation_round",
        "effective_thinking_records": dict(sorted(Counter(
            str(r.get("effective_thinking", "unknown")) for r in real).items())),
        "new_generation_usage": {
            "scope": "this_report_artifact", "input_tokens": 0, "output_tokens": 0,
            "requests": 0, "complete": True,
        } if historical else {
            "scope": "this_report_artifact",
            "input_tokens": overall["usage"]["observed_input_tokens"],
            "output_tokens": overall["usage"]["observed_output_tokens"],
            "requests": sum(r["requests"] for r in real) if requests_known else None,
            "complete": overall["usage"]["complete"] and requests_known,
        },
    }
    # summarize_report accepts old reports without latency metadata. Here include
    # only finite observations and disclose missing data; never infer zero latency.
    latencies = [row["latency_ms"] for row, _ in reviewed.values()
                 if type(row.get("latency_ms")) in {int, float}
                 and math.isfinite(row["latency_ms"]) and row["latency_ms"] >= 0]
    return {
        "report_sha256": canonical_sha256(report), "planned_runs": overall["planned_runs"],
        "observed_runs": overall["observed_runs"], "missing_runs": overall["missing_runs"],
        "failed_runs": overall["failed_runs"],
        "complete_task_runs": semantic["complete_task_runs"],
        "complete_task_rate": semantic["complete_task_rate"],
        "automatic": overall["automatic"], "engineering": overall["engineering"],
        "semantic": semantic, "usage": usage,
        "latency_ms": {
            "p50": _percentile(latencies, .5), "p95": _percentile(latencies, .95),
            "observed_runs": len(latencies), "missing_runs": len(reviewed) - len(latencies),
            "measurement_scope": usage["measurement_scope"],
            "workflow_scope": sorted({str(row.get("latency_scope", "unspecified")) for row, _ in reviewed.values()}),
        },
    }


def _bootstrap(pairs, iterations, seed):
    clusters = defaultdict(list)
    for pair in pairs:
        clusters[pair["group_id"]].append(int(pair["candidate_passed"]) - int(pair["baseline_passed"]))
    all_differences = [item for cluster in clusters.values() for item in cluster]
    result = {
        "metric": "complete_task_rate", "difference": "candidate - baseline",
        "estimate": sum(all_differences) / len(all_differences), "ci95": None,
        "paired_runs": len(pairs), "meeting_groups": len(clusters),
        "resampling_unit": "related_meeting_group", "iterations": iterations, "seed": seed,
        "status": "insufficient_meeting_groups",
        "by_group": [{"group_id": group, "paired_runs": len(values),
                      "complete_task_rate_difference": sum(values) / len(values)}
                     for group, values in sorted(clusters.items())],
    }
    if len(clusters) >= 2:
        generator = random.Random(seed)
        values = [clusters[group] for group in sorted(clusters)]
        estimates = []
        for _ in range(iterations):
            sampled = [value for cluster in generator.choices(values, k=len(values)) for value in cluster]
            estimates.append(sum(sampled) / len(sampled))
        result.update(ci95=[_percentile(estimates, .025), _percentile(estimates, .975)], status="diagnostic_interval")
    return result


def compare_evaluations(baseline_report, candidate_report, baseline_annotations,
                        candidate_annotations, *, reviewer_type="agent", iterations=2000, seed=0) -> dict:
    """Compare identical planned inputs with complete, verified semantic judgments.

    Reports may be dictionaries or JSON paths; annotations must be normalized by
    evaluation_review.import_annotations. Incomplete or mismatched inputs raise
    ValueError instead of silently dropping cases. A case is fully passed only if
    every one of its paired retrieval conditions/repetitions passes.
    """
    if reviewer_type not in {"human", "agent"} or type(iterations) is not int or iterations < 100:
        raise ValueError("An explicit reviewer type and >=100 bootstrap iterations are required")
    if type(seed) is not int:
        raise ValueError("Bootstrap seed must be an integer")
    baseline, candidate = _read_json(baseline_report), _read_json(candidate_report)
    before, config_before = _complete_report(baseline, baseline_annotations, reviewer_type)
    after, config_after = _complete_report(candidate, candidate_annotations, reviewer_type)
    if baseline["dataset_sha256"] != candidate["dataset_sha256"]:
        raise ValueError("Paired rounds must have the same dataset SHA")
    if set(before) != set(after):
        raise ValueError("Paired rounds must have identical planned case/mode/repetition inputs")
    critical_fields = (config_before.keys() | config_after.keys()) - _ALLOWED_CONFIG_DIFFERENCES
    for key in sorted(critical_fields):
        if key not in config_before or key not in config_after or config_before[key] != config_after[key]:
            raise ValueError(f"Generation/retrieval configuration mismatch: {key}")
    pairs = []
    case_outcomes = defaultdict(list)
    for identifier in sorted(before):
        row_before, ann_before = before[identifier]
        row_after, ann_after = after[identifier]
        for field in _ROW_FIELDS:
            if row_before[field] != row_after[field]:
                raise ValueError(f"Paired input mismatch for {identifier[0]}: {field}")
        passed_before, passed_after = bool(_task_pass(row_before, ann_before)), bool(_task_pass(row_after, ann_after))
        case_outcomes[identifier[0]].append((passed_before, passed_after))
        pairs.append({
            "case_id": identifier[0], "retrieval_mode": identifier[1], "repetition": identifier[2],
            "group_id": row_before["group_id"], "split": row_before["split"],
            "baseline_evaluation_id": row_before["evaluation_id"],
            "candidate_evaluation_id": row_after["evaluation_id"],
            "baseline_passed": passed_before, "candidate_passed": passed_after,
            "baseline_retrieval_status": _retrieval_status(row_before, row_before.get("result") or {}),
            "candidate_retrieval_status": _retrieval_status(row_after, row_after.get("result") or {}),
            "transition": _transition(passed_before, passed_after),
            "baseline_issues": _issues(row_before, ann_before),
            "candidate_issues": _issues(row_after, ann_after),
        })
    changes = {transition: [] for transition in _TRANSITIONS}
    for case_id, outcomes in sorted(case_outcomes.items()):
        changes[_transition(all(before for before, _ in outcomes), all(after for _, after in outcomes))].append(case_id)
    changes.update(paired_runs=pairs, paired_run_counts={
        transition: sum(pair["transition"] == transition for pair in pairs) for transition in _TRANSITIONS
    })
    metrics_before = _metrics(baseline, baseline_annotations, before, reviewer_type)
    metrics_after = _metrics(candidate, candidate_annotations, after, reviewer_type)
    before_retrieval_failures = {
        side: [pair[f"{side}_evaluation_id"] for pair in pairs
               if pair[f"{side}_retrieval_status"] == "not_executed_due_to_failure"]
        for side in ["baseline", "candidate"]
    }
    all_retrieval_executed = not any(before_retrieval_failures.values())
    same_latency_scope = all(
        isinstance(before[key][0].get("latency_scope"), str)
        and bool(before[key][0]["latency_scope"].strip())
        and before[key][0]["latency_scope"] == after[key][0].get("latency_scope")
        for key in before
    )
    usage_complete = metrics_before["usage"]["complete"] and metrics_after["usage"]["complete"]
    latency_complete = (same_latency_scope and metrics_before["latency_ms"]["missing_runs"] == 0
                        and metrics_after["latency_ms"]["missing_runs"] == 0)
    resource_differences = {
        "basis": "candidate - baseline; recorded original generation measurements",
        **{key: metrics_after["usage"][f"observed_{key}"] - metrics_before["usage"][f"observed_{key}"]
           if usage_complete else None for key in ["input_tokens", "output_tokens"]},
        "requests": (metrics_after["usage"]["observed_requests"] - metrics_before["usage"]["observed_requests"]
                     if metrics_before["usage"]["requests_complete"] and metrics_after["usage"]["requests_complete"]
                     else None),
        **{f"latency_ms_{key}": metrics_after["latency_ms"][key] - metrics_before["latency_ms"][key]
           if latency_complete else None for key in ["p50", "p95"]},
        "cost": None, "cost_status": "unknown_no_verified_price_schedule",
    }
    historical = any((report.get("provenance") or {}).get("historical_rescore_only") is True
                     for report in [baseline, candidate])
    changed_config = {
        key: {"baseline": config_before.get(key), "candidate": config_after.get(key)}
        for key in sorted(_ALLOWED_CONFIG_DIFFERENCES) if config_before.get(key) != config_after.get(key)
    }
    limitations = [
        "Same-input paired diagnosis is not a randomized concurrent repeated A/B experiment; provider drift and generation variation remain possible.",
        "Selected regression cases measure this fixed set, not unseen meetings or population generalization.",
        "Changes to rubric/dataset are rejected; scoring calibration is not credited as implementation improvement.",
        "Semantic reviewer provenance is asserted and hash-bound, not identity authentication or proof of judgment correctness.",
        "Claims are answer-array items; any erroneous subclaim fails its item. Citation entailment rates count only citations actually emitted.",
        "Meeting-group bootstrap intervals with few groups are diagnostic, not population guarantees; repeated runs stay in their meeting group.",
        "Token and request records are observed resource usage; monetary costs remain unknown without verified billing or a price schedule.",
        "Prompt/source differences are allowed implementation changes; the comparison cannot attribute gains to individual simultaneous changes.",
        "Recorded terminal failures with explicit errors remain in every planned task denominator, even when no draft was produced; they cannot pass.",
    ]
    if reviewer_type == "agent":
        limitations.append("Agent semantic review is diagnostic and cannot satisfy a human-review quality gate.")
    if historical:
        limitations.append("Historical rescore usage/latency are reused original generation observations, not new calls incurred by rescoring or comparison.")
    if config_before["fake"]:
        limitations.append("Fake generation validates engineering plumbing only and cannot measure real model quality.")
    if not same_latency_scope:
        limitations.append("Latency scope is missing or differs between paired runs; observed timings are retained but latency differences are not computed.")
    if not all_retrieval_executed:
        limitations.append("Some recorded failures preceded retrieval. Their planned conditions remain paired, while actual retrieval is labeled not_executed_due_to_failure, not a successful execution.")
    return {
        "schema_version": 1, "kind": "paired_evaluation_comparison",
        "dataset_sha256": baseline["dataset_sha256"], "reviewer_type": reviewer_type,
        "comparability_checks": {
            "passed": True, "complete_schema2_reports": True, "all_planned_terminal_records_present": True,
            "all_planned_outputs_present": all(isinstance((row.get("result") or {}).get("draft"), dict)
                                               for rows in [before, after] for row, _ in rows.values()),
            "all_selected_reviews_assessable_and_verified": True, "same_dataset_sha256": True,
            "identical_paired_inputs_and_rubrics": True,
            "same_actual_retrieval_without_fallback": all_retrieval_executed,
            "executed_retrieval_matches_requested_without_fallback": True,
            "not_executed_due_to_failure": before_retrieval_failures,
            "frozen_configuration_hashes_verified": True, "same_generation_and_retrieval_parameters": True,
            "matched_configuration_fields": sorted(critical_fields),
            "paired_planned_retrieval_modes": sorted({key[1] for key in before}),
            "actual_planned_retrieval_modes": sorted({row["actual_retrieval_mode"]
                                                     for rows in [before, after] for row, _ in rows.values()
                                                     if row.get("actual_retrieval_mode") is not None}),
            "allowed_configuration_changes": changed_config,
            "source_sha256_changed": baseline.get("source_sha256") != candidate.get("source_sha256"),
        },
        "metric_scope": {
            "design": "historical_paired_diagnosis" if historical else "same_input_paired_diagnosis",
            "task_success": "assessable overall=full plus status and all hard execution/response/citation contracts",
            "task_denominator": "all planned runs, paired exactly", "paired_runs": len(pairs),
            "recorded_terminal_failures_count_as_failed_tasks": True,
            "unique_cases": len(case_outcomes), "reviewer_type": reviewer_type,
            "case_transition_policy": "A case passes only when every paired condition/repetition passes; case lists are disjoint.",
            "semantic_rates": "micro averages over all assessable selected-reviewer outputs",
            "same_explicit_latency_scope": same_latency_scope,
            "resource_differences_require_complete_observations": True,
            "comparison_itself_new_generation_calls": 0,
            "human_quality_approval": False,
        },
        "baseline": metrics_before, "candidate": metrics_after,
        "complete_task_rate_difference": metrics_after["complete_task_rate"] - metrics_before["complete_task_rate"],
        "resource_differences": resource_differences,
        "changes": changes, "meeting_group_bootstrap": _bootstrap(pairs, iterations, seed),
        "limitations": limitations,
    }
