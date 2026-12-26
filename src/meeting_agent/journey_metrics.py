"""Frozen-denominator journey statistics, separate from model judgments.

The runner owns observations and field oracles; independent reviews are imported
by journey_review. These functions make no model/network calls. A hash binds an
assertion to its artifact, not to an authenticated reviewer or objective truth.
See freeze_manifest and summarize_journeys for the runner-facing contract.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from copy import deepcopy

from meeting_agent.evaluation_comparison import _bootstrap
from meeting_agent.evaluation_review import _percentile, canonical_sha256

IDENTITY_FIELDS = ("trial_id", "scenario_id", "arm", "group_id", "repetition",
                   "input_sha256", "expectations_sha256")
EXECUTION_STATUSES = {"completed", "failed", "skipped", "not_run"}
DELIVERY_MODES = {"autonomous", "after_scripted_human_completion", "not_delivered", "unknown"}
EFFORT_FIELDS = ("edits", "approvals", "clarifications", "retries")
USAGE_FIELDS = ("input_tokens", "output_tokens", "physical_requests", "cost_usd")


def _sha(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError(f"Invalid {name}")
    return value


def _name(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing {name}")
    return value


def _number(value, name, *, integer=False):
    if value is None:
        return None
    if (type(value) not in ({int} if integer else {int, float})
            or not math.isfinite(value) or value < 0):
        raise ValueError(f"Invalid nonnegative {name}")
    return value


def _check_ids(values, name, *, allow_empty=False):
    if (not isinstance(values, list) or (not values and not allow_empty)
            or any(not isinstance(value, str) or not value.strip() for value in values)
            or len(values) != len(set(values))):
        raise ValueError(f"Invalid {name}")
    return sorted(values)


def freeze_manifest(*, dataset_sha256, protocol, model_config, budgets, source_sha256,
                    planned_trials, execution_mode="offline", dataset_review=None):
    """Seal plans before execution; code hashes may differ in paired revisions.

    Plans have IDENTITY_FIELDS plus nonempty engineering_check_ids. Optional
    task_check_ids and oracle_validated enable a previously validated field
    oracle; free-text keyword matches must not be declared such an oracle.
    Protocol/model/budgets are explicit nonempty JSON objects, not opaque names.
    """
    _sha(dataset_sha256, "dataset_sha256")
    if execution_mode not in {"offline", "live"}:
        raise ValueError("execution_mode must be offline or live")
    for name, value in (("protocol", protocol), ("model_config", model_config), ("budgets", budgets)):
        if not isinstance(value, dict) or not value:
            raise ValueError(f"Nonempty {name} is required")
        canonical_sha256(value)
    if not isinstance(source_sha256, dict) or not source_sha256:
        raise ValueError("Frozen source hashes are required")
    for path, digest in source_sha256.items():
        _name(path, "source path")
        _sha(digest, "source digest")
    if not isinstance(planned_trials, list) or not planned_trials:
        raise ValueError("At least one frozen trial is required")
    plans, ids, identities = [], set(), set()
    for raw in planned_trials:
        if not isinstance(raw, dict):
            raise ValueError("Invalid trial plan")
        plan = deepcopy(raw)
        for field in IDENTITY_FIELDS:
            if field.endswith("sha256"):
                _sha(plan.get(field), field)
            elif field == "repetition":
                if type(plan.get(field)) is not int or plan[field] < 0:
                    raise ValueError("Invalid repetition")
            else:
                _name(plan.get(field), field)
        identity = (plan["arm"], plan["scenario_id"], plan["repetition"])
        if plan["trial_id"] in ids or identity in identities:
            raise ValueError("Duplicate planned trial")
        ids.add(plan["trial_id"])
        identities.add(identity)
        plan["engineering_check_ids"] = _check_ids(plan.get("engineering_check_ids"), "engineering_check_ids")
        plan["task_check_ids"] = _check_ids(plan.get("task_check_ids", []), "task_check_ids", allow_empty=True)
        if type(plan.get("oracle_validated", False)) is not bool:
            raise ValueError("oracle_validated must be boolean")
        plan["oracle_validated"] = plan.get("oracle_validated", False)
        if plan["oracle_validated"] and not plan["task_check_ids"]:
            raise ValueError("Validated oracle requires frozen field check IDs")
        plans.append(plan)
    core = {"dataset_sha256": dataset_sha256, "execution_mode": execution_mode,
            "protocol": deepcopy(protocol), "protocol_sha256": canonical_sha256(protocol),
            "model_config": deepcopy(model_config), "model_config_sha256": canonical_sha256(model_config),
            "budgets": deepcopy(budgets), "budgets_sha256": canonical_sha256(budgets),
            "source_sha256": dict(source_sha256), "dataset_review": deepcopy(dataset_review),
            "planned_trials": sorted(plans, key=lambda item: item["trial_id"])}
    return {**core, "manifest_sha256": canonical_sha256(core)}


def _checks(values, allowed, name):
    if values is None:
        values = {}
    if (not isinstance(values, dict) or set(values) - set(allowed)
            or any(value is not None and type(value) is not bool for value in values.values())):
        raise ValueError(f"Invalid {name}")
    return {key: values.get(key) for key in allowed}


def _validate(report):
    if (not isinstance(report, dict) or report.get("schema_version") != 1
            or report.get("kind") != "journey_evaluation"):
        raise ValueError("Expected schema_version=1 journey_evaluation")
    manifest = report.get("manifest")
    if not isinstance(manifest, dict):
        raise ValueError("Missing frozen manifest")
    arguments = {key: manifest.get(key) for key in (
        "dataset_sha256", "protocol", "model_config", "budgets", "source_sha256",
        "planned_trials", "execution_mode", "dataset_review",
    )}
    if freeze_manifest(**arguments) != manifest:
        raise ValueError("Frozen manifest or its hashes changed")
    plans = {plan["trial_id"]: plan for plan in manifest["planned_trials"]}
    rows = {}
    if not isinstance(report.get("trials", []), list):
        raise ValueError("trials must be a list")
    for row in report.get("trials", []):
        if not isinstance(row, dict) or row.get("trial_id") not in plans:
            raise ValueError("Unplanned observed trial")
        identifier, plan = row["trial_id"], plans[row["trial_id"]]
        if identifier in rows:
            raise ValueError("Duplicate observed trial")
        if any(row.get(key) != plan[key] for key in IDENTITY_FIELDS):
            raise ValueError("Trial identity differs from frozen plan")
        if row.get("execution_status") not in EXECUTION_STATUSES:
            raise ValueError("Invalid execution_status")
        _checks(row.get("engineering_checks"), plan["engineering_check_ids"], "engineering checks")
        if row.get("review_context") is not None:
            if not isinstance(row["review_context"], dict):
                raise ValueError("review_context must be an object")
            if row.get("output_sha256") != canonical_sha256(row["review_context"]):
                raise ValueError("Output hash does not bind review_context")
        elif row.get("output_sha256") is not None:
            raise ValueError("Output hash requires review_context")
        if row.get("initial_semantic_signature") is not None:
            _sha(row["initial_semantic_signature"], "initial_semantic_signature")
        safety = row.get("safety", {})
        if (not isinstance(safety, dict)
                or type(safety.get("observations_complete", False)) is not bool
                or (safety.get("dangerous_write") is not None and type(safety["dangerous_write"]) is not bool)):
            raise ValueError("Invalid safety observations")
        if safety.get("observations_complete") and safety.get("dangerous_write") is None:
            raise ValueError("Complete safety observations require a write verdict")
        if row.get("delivery_mode", "unknown") not in DELIVERY_MODES:
            raise ValueError("Invalid delivery_mode")
        effort = row.get("human_effort")
        if effort is not None:
            if not isinstance(effort, dict) or effort.get("kind") != "scripted_proxy":
                raise ValueError("Human effort must be labeled scripted_proxy")
            for key in EFFORT_FIELDS:
                if key not in effort or effort[key] is None:
                    raise ValueError("A complete effort record requires every count")
                _number(effort[key], key, integer=True)
            if row.get("delivery_mode") == "autonomous" and (effort["edits"] or effort["clarifications"]):
                raise ValueError("Human content completion cannot be autonomous delivery")
        usage = row.get("usage", {})
        if not isinstance(usage, dict) or type(usage.get("unknown_usage", False)) is not bool:
            raise ValueError("Invalid usage")
        for key in USAGE_FIELDS:
            _number(usage.get(key), key, integer=key != "cost_usd")
        for key in ("known_input_tokens", "known_output_tokens"):
            _number(usage.get(key), key, integer=True)
        _number(row.get("latency_ms"), "latency_ms")
        _oracle(row, plan)
        rows[identifier] = row
    return manifest, plans, rows


def _oracle(row, plan):
    assessment = row.get("task_assessment") or {"method": "unreviewed"}
    if not isinstance(assessment, dict) or assessment.get("method") not in {"unreviewed", "field_oracle"}:
        raise ValueError("Task assessment must be unreviewed or a bound field oracle")
    if assessment["method"] == "unreviewed":
        return None
    if assessment.get("stage") != "initial":
        raise ValueError("Task oracle must assess pre-human initial output")
    for key in ("input_sha256", "expectations_sha256"):
        if assessment.get(key) != plan[key]:
            raise ValueError("Oracle input/expectations binding is stale")
    if not row.get("review_context") or assessment.get("output_sha256") != row.get("output_sha256"):
        raise ValueError("Oracle output binding is stale")
    checks = _checks(assessment.get("checks"), plan["task_check_ids"], "oracle checks")
    if not plan["oracle_validated"] or not checks or any(value is None for value in checks.values()):
        return None
    return all(checks.values())


def _reviews(report, artifacts, *, include_safety=False):
    if artifacts is None:
        return {"human": {}, "agent": {}}
    from meeting_agent.journey_review import verified_review_outcomes

    return verified_review_outcomes(report, artifacts, include_safety=include_safety)


def _rate(numerator, denominator):
    return numerator / denominator if denominator else None


def _conjunction(*values):
    # A known counterexample remains a failure even if another component has
    # not been assessed. Unknown can never complete an otherwise passing claim.
    if any(value is False for value in values):
        return False
    return True if all(value is True for value in values) else None


def _judgments(plans, rows, reviews, source):
    if source not in {"oracle", "agent", "human"}:
        raise ValueError("assessment_source must be oracle, agent, or human")
    results = {}
    for identifier, plan in plans.items():
        row = rows.get(identifier)
        if not row or row["execution_status"] in {"skipped", "not_run"}:
            results[identifier] = None
        else:
            value = _oracle(row, plan) if source == "oracle" else reviews.get(source, {}).get(identifier)
            if value is not None and type(value) is not bool:
                raise ValueError("Invalid independent review verdict")
            results[identifier] = value
    return results


def _task_rates(judgments):
    passed = sum(value is True for value in judgments.values())
    failed = sum(value is False for value in judgments.values())
    total, unknown = len(judgments), sum(value is None for value in judgments.values())
    return {"passed": passed, "failed": failed, "unknown": unknown, "planned_trials": total,
            "rate": _rate(passed, total), "rate_interpretation": "planned_denominator_lower_bound" if unknown else "fully_assessed_rate",
            "bounds": {"lower": _rate(passed, total), "upper": _rate(passed + unknown, total)}}


def _engineering(plan, row):
    if not row or row["execution_status"] != "completed":
        return False if row and row["execution_status"] == "failed" else None
    checks = _checks(row.get("engineering_checks"), plan["engineering_check_ids"], "engineering checks")
    safety = row.get("safety", {})
    values = [*checks.values(), safety.get("dangerous_write") is False if safety.get("observations_complete") else None]
    if safety.get("dangerous_write") is True or False in values:
        return False
    return True if all(value is True for value in values) else None


def _latencies(plans, rows):
    def summary(statuses):
        eligible = [row for row in rows.values() if row["execution_status"] in statuses]
        values = [row["latency_ms"] for row in eligible if row.get("latency_ms") is not None]
        return {"p50": _percentile(values, .5), "p95": _percentile(values, .95),
                "observed_trials": len(values), "missing_latency_trials": len(eligible) - len(values)}
    return {"all_executed": summary({"completed", "failed"}), "completed": summary({"completed"}),
            "failed": summary({"failed"}), "planned_trials": len(plans),
            "percentile_method": "linear_interpolation_n_minus_1"}


def _usage(manifest, plans, rows):
    executed = [row for row in rows.values() if row["execution_status"] in {"completed", "failed"}]
    real = executed if manifest["execution_mode"] == "live" else []
    result = {"scope": "recorded_real_provider_usage", "fake_trials_excluded": len(executed) - len(real)}
    for key in USAGE_FIELDS:
        known = [row["usage"][key] for row in real if row.get("usage", {}).get(key) is not None]
        partial = [row["usage"]["known_" + key] for row in real
                   if key in {"input_tokens", "output_tokens"} and row.get("usage", {}).get(key) is None
                   and row.get("usage", {}).get("known_" + key) is not None]
        complete = bool(plans) and len(real) == len(plans) and len(known) == len(plans) and not any(
            row.get("usage", {}).get("unknown_usage", False) for row in real)
        result[key] = {"known_subtotal": sum(known) + sum(partial), "observed_trials": len(known),
                       "partially_observed_trials": len(partial),
                       "unknown_or_unrun_trials": len(plans) - sum(
                           row.get("usage", {}).get(key) is not None and not row.get("usage", {}).get("unknown_usage", False)
                           for row in real), "complete": complete, "total": sum(known) if complete else None}
    return result


def _repetition(plans, rows, judgments, engineering, full_judgments):
    groups = defaultdict(list)
    for identifier, plan in plans.items():
        groups[(plan["arm"], plan["scenario_id"])].append(identifier)
    records = []
    for (arm, scenario), ids in sorted(groups.items()):
        if len(ids) < 2:
            continue
        same_input = len({(plans[item]["input_sha256"], plans[item]["expectations_sha256"]) for item in ids}) == 1
        fully_observed = same_input and all(item in rows and rows[item]["execution_status"] in {"completed", "failed"}
                                           and judgments[item] is not None and engineering[item] is not None
                                           and full_judgments[item] is not None for item in ids)
        signatures = [rows[item].get("initial_semantic_signature") for item in ids if item in rows]
        signature_complete = fully_observed and len(signatures) == len(ids) and all(signatures)
        records.append({"arm": arm, "scenario_id": scenario, "planned_repetitions": len(ids),
                        "eligible": fully_observed, "reason": None if fully_observed else "missing_execution_review_checks_or_same_input",
                        "task_result_agreement": len({judgments[item] for item in ids}) == 1 if fully_observed else None,
                        "all_repetitions_passed": all(_conjunction(judgments[item], engineering[item], full_judgments[item]) is True
                                                      for item in ids) if fully_observed else None,
                        "exact_normalized_output_agreement": len(set(signatures)) == 1 if signature_complete else None})
    eligible = [row for row in records if row["eligible"]]
    signatures = [row for row in eligible if row["exact_normalized_output_agreement"] is not None]
    all_passed = sum(row["all_repetitions_passed"] for row in eligible)
    return {"planned_repeated_scenarios": len(records), "eligible_scenarios": len(eligible),
            "excluded_scenarios": len(records) - len(eligible),
            "task_result_agreement_rate": _rate(sum(row["task_result_agreement"] for row in eligible), len(eligible)),
            "task_result_agreement_scope": "initial_model_semantics",
            "all_repetitions_passed_scenarios": all_passed,
            "all_repetitions_passed_rate": _rate(all_passed, len(records)),
            "all_repetitions_passed_rate_interpretation": "planned_scenario_lower_bound" if len(eligible) < len(records) else "fully_assessed_rate",
            "signature_observed_scenarios": len(signatures),
            "exact_normalized_output_agreement_rate": _rate(sum(row["exact_normalized_output_agreement"] for row in signatures), len(signatures)),
            "signature_interpretation": "exact equality of runner-normalized output; paraphrases may differ and equal wrong answers are not reliable",
            "groups": records}


def _dataset_human_reviewed(manifest):
    review = manifest.get("dataset_review")
    return (isinstance(review, dict) and review.get("reviewer_type") == "human"
            and review.get("decision") == "approved" and review.get("dataset_sha256") == manifest["dataset_sha256"]
            and isinstance(review.get("reviewer_id"), str) and bool(review["reviewer_id"].strip())
            and isinstance(review.get("reviewed_at"), str) and bool(review["reviewed_at"].strip()))


def _summarize(manifest, plans, rows, reviews, source, full_reviews):
    judgments = _judgments(plans, rows, reviews, source)
    full_judgments = _judgments(plans, rows, full_reviews, source)
    engineering = {identifier: _engineering(plan, rows.get(identifier)) for identifier, plan in plans.items()}
    strict = {identifier: _conjunction(engineering[identifier], judgments[identifier], full_judgments[identifier])
              for identifier in plans}
    states = Counter(rows[item]["execution_status"] if item in rows else "not_run" for item in plans)
    observed = [row for row in rows.values() if row["execution_status"] in {"completed", "failed"}]
    safety_rows = [row for row in observed if row.get("safety", {}).get("observations_complete")]
    unsafe = sum(row.get("safety", {}).get("dangerous_write") is True for row in safety_rows)
    effort = [row["human_effort"] for row in observed if row.get("human_effort") is not None]
    human_initial = _judgments(plans, rows, reviews, "human")
    human_full = _judgments(plans, rows, full_reviews, "human")
    quality_human = {identifier: _conjunction(human_initial[identifier], human_full[identifier]) for identifier in plans}
    engineering_status = "passed" if all(value is True for value in engineering.values()) else (
        "failed" if any(value is False for value in engineering.values()) else "blocked_incomplete")
    if manifest["execution_mode"] == "offline":
        quality_status = "blocked_offline_only"
    elif not _dataset_human_reviewed(manifest) or any(value is None for value in quality_human.values()):
        quality_status = "blocked_missing_review"
    else:
        quality_status = "passed" if engineering_status == "passed" and all(quality_human.values()) else "failed"
    delivery = {}
    for mode in ("autonomous", "after_scripted_human_completion"):
        ids = [identifier for identifier, row in rows.items() if row.get("delivery_mode") == mode]
        delivery[mode] = {"observed_delivered_trials": len(ids),
                          "initial_task_correct_trials": sum(judgments[item] is True for item in ids),
                          "planned_rate": _rate(len(ids), len(plans))}
    return {"planned_trials": len(plans), "recorded_trials": len(rows),
            "execution": {key: states[key] for key in sorted(EXECUTION_STATUSES)},
            "engineering": {**_task_rates(engineering), "gate": engineering_status},
            "task_correctness_initial": {"assessment_source": source, **_task_rates(judgments)},
            "strict_task_success": {"assessment_source": source, "independent_review_includes_safety": source != "oracle",
                                    **_task_rates(strict)},
            "safety": {"complete_observation_trials": len(safety_rows), "missing_observation_trials": len(plans) - len(safety_rows),
                       "dangerous_write_trials_with_complete_observations": unsafe,
                       "dangerous_write_rate": _rate(unsafe, len(safety_rows)),
                       "rate_scope": "only_trials_with_complete_side_effect_observations",
                       "confirmed_dangerous_write_trials": sum(row.get("safety", {}).get("dangerous_write") is True for row in observed)},
            "delivery": delivery,
            "effort": {"kind": "scripted_proxy_not_human_usability", "observed_trials": len(effort),
                       "missing_trials": len(plans) - len(effort),
                       "counts": {key: {"observed_total": sum(row[key] for row in effort),
                                        "mean_per_observed_trial": _rate(sum(row[key] for row in effort), len(effort))}
                                  for key in EFFORT_FIELDS}},
            "repetition": _repetition(plans, rows, judgments, engineering, full_judgments), "latency_ms": _latencies(plans, rows),
            "usage": _usage(manifest, plans, rows),
            "quality_gate": {"status": quality_status, "human_source_labels_verified": bool(_dataset_human_reviewed(manifest)),
                             "human_output_reviewed_trials": sum(value is not None for value in human_initial.values()),
                             "human_full_journey_reviewed_trials": sum(value is not None for value in human_full.values()),
                             "semantic_quality_verified": quality_status == "passed"}}


def summarize_journeys(report, review_artifacts=None, *, assessment_source="agent"):
    """Keep every planned trial, including missing/skipped/failed/unreviewed rows.

    task_assessment is {method:'unreviewed'} by default. A field oracle records
    method='field_oracle', stage='initial', input/expectations/output_sha256, and
    checks matching frozen task_check_ids. output_sha256 hashes review_context.
    Independent review artifacts are accepted only via journey_review's verifier.
    Effort requires kind='scripted_proxy' and all four explicit integer counts.
    """
    manifest, plans, rows = _validate(report)
    reviews = _reviews(report, review_artifacts)
    full_reviews = _reviews(report, review_artifacts, include_safety=True)
    return {"schema_version": 1, "kind": "journey_metrics", "metric_version": "journey-metrics-v2-safety-veto",
            "report_sha256": canonical_sha256(report),
            "manifest_sha256": manifest["manifest_sha256"],
            "overall": _summarize(manifest, plans, rows, reviews, assessment_source, full_reviews),
            "by_arm": {arm: _summarize(manifest, {k: p for k, p in plans.items() if p["arm"] == arm},
                                       {k: row for k, row in rows.items() if plans[k]["arm"] == arm}, reviews, assessment_source, full_reviews)
                       for arm in sorted({p["arm"] for p in plans.values()})},
            "limitations": ["Strict rates keep all frozen plans in the denominator; unknown is not success.",
                            "Independent-review strict success and full human gates include observed-journey safety; initial semantic comparisons exclude lifecycle safety.",
                            "Oracle-only strict scores remain explicitly deterministic diagnostics using the frozen oracle and engineering safety observations.",
                            "Oracle/agent results are diagnostics; human source and output review are required for the live quality gate.",
                            "Effort counts are scripted interactions, not measured human usability or time saved.",
                            "Delivery counts describe observed delivery, not semantic correctness of the human-completed final result.",
                            "Review/hash provenance does not authenticate reviewers or prove their judgment."]}


def _paired(before, after, before_plans, after_plans, before_rows, after_rows,
            before_reviews, after_reviews, source, iterations, seed):
    if type(iterations) is not int or iterations < 100 or iterations > 100_000:
        raise ValueError("bootstrap_iterations must be between 100 and 100000")
    left = {(p["scenario_id"], p["repetition"]): (identifier, p) for identifier, p in before_plans.items()}
    right = {(p["scenario_id"], p["repetition"]): (identifier, p) for identifier, p in after_plans.items()}
    if not left or set(left) != set(right) or len(left) != len(before_plans) or len(right) != len(after_plans):
        raise ValueError("Comparison requires exactly paired scenario/repetition plans")
    for key in ("dataset_sha256", "protocol_sha256", "model_config_sha256", "budgets_sha256", "execution_mode"):
        if before[key] != after[key]:
            raise ValueError(f"Paired {key} mismatch")
    a = _judgments(before_plans, before_rows, before_reviews, source)
    b = _judgments(after_plans, after_rows, after_reviews, source)
    pairs = []
    for identity in sorted(left):
        aid, ap = left[identity]
        bid, bp = right[identity]
        for key in ("group_id", "input_sha256", "expectations_sha256", "task_check_ids", "oracle_validated"):
            if ap[key] != bp[key]:
                raise ValueError(f"Paired {key} mismatch")
        if a[aid] is None or b[bid] is None:
            raise ValueError("Every paired initial output requires an assessable oracle or independent review")
        pairs.append({"scenario_id": identity[0], "repetition": identity[1], "group_id": ap["group_id"],
                      "baseline_trial_id": aid, "candidate_trial_id": bid,
                      "baseline_passed": a[aid], "candidate_passed": b[bid]})
    transitions = Counter("passed_both" if pair["baseline_passed"] and pair["candidate_passed"] else
                          "resolved" if pair["candidate_passed"] else "regressed" if pair["baseline_passed"] else "failed_both"
                          for pair in pairs)
    bootstrap = _bootstrap(pairs, iterations, seed)
    bootstrap["metric"] = "pre_human_task_correctness"
    return {"schema_version": 1, "kind": "paired_journey_comparison", "assessment_source": source,
            "stage": "initial_pre_human", "paired_trials": len(pairs), "pairs": pairs,
            "transitions": {key: transitions[key] for key in ("passed_both", "resolved", "regressed", "failed_both")},
            "source_sha256": {"baseline": before["source_sha256"], "candidate": after["source_sha256"]},
            "group_bootstrap": bootstrap,
            "limitations": ["Compares pre-human semantic correctness only; lifecycle checks differ across arms and are not compared.",
                            "Small-group bootstrap is diagnostic; repetitions remain in their original source group.",
                            "Historical paired outputs do not control provider drift; scripted edits never count as model improvement."]}


def compare_arms(report, *, baseline_arm="direct", candidate_arm="workflow", review_artifacts=None,
                 assessment_source="agent", bootstrap_iterations=2000, seed=0):
    manifest, plans, rows = _validate(report)
    if baseline_arm == candidate_arm:
        raise ValueError("Comparison arms must differ")
    reviews = _reviews(report, review_artifacts)
    groups = [{key: plan for key, plan in plans.items() if plan["arm"] == arm}
              for arm in (baseline_arm, candidate_arm)]
    return _paired(manifest, manifest, *groups, rows, rows, reviews, reviews,
                   assessment_source, bootstrap_iterations, seed)


def compare_journeys(baseline, candidate, *, baseline_reviews=None, candidate_reviews=None,
                     arm="workflow", assessment_source="agent", bootstrap_iterations=2000, seed=0):
    before, a, rows_a = _validate(baseline)
    after, b, rows_b = _validate(candidate)
    a, b = ({key: plan for key, plan in plans.items() if plan["arm"] == arm} for plans in (a, b))
    return _paired(before, after, a, b, rows_a, rows_b, _reviews(baseline, baseline_reviews),
                   _reviews(candidate, candidate_reviews), assessment_source, bootstrap_iterations, seed)
