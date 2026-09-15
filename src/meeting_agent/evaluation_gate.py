"""Frozen-baseline regression gates, with retrieval and semantic quality kept separate.

Implementation hashes are audit metadata, not comparison keys: changes to the
implementation are exactly what a regression gate must permit evaluating.
"""

import hashlib
import json
import math
from datetime import UTC, datetime
from typing import Any

RETRIEVAL_METRICS = {
    "all_evidence_hit_rate": "at_least",
    "unanswerable_rejection_rate": "at_least",
    "answerable_false_rejection_rate": "at_most",
}
SEMANTIC_METRICS = {
    "complete_task_rate": "at_least",
    "facts_recall": "at_least",
    "grounded_claim_precision": "at_least",
    "actions_precision": "at_least",
    "actions_recall": "at_least",
    "correct_abstention_rate": "at_least",
    "false_abstention_rate": "at_most",
}


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def _digest(value: Any, name: str) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise ValueError(f"{name} must be a SHA-256 digest")
    try:
        int(value, 16)
    except ValueError as exc:
        raise ValueError(f"{name} must be a SHA-256 digest") from exc
    return value


def _metric(value: Any, name: str) -> float | None:
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{name} must be a finite rate between zero and one")
    return value


def _comparison(name: str, current: Any, baseline: Any, direction: str) -> dict:
    current = _metric(current, name)
    baseline = _metric(baseline, name)
    # A previously measurable category must not disappear into null/missing.
    passed = True if baseline is None else (
        current is not None and (
            current + 1e-12 >= baseline if direction == "at_least"
            else current - 1e-12 <= baseline
        )
    )
    return {"metric": name, "current": current, "baseline": baseline,
            "direction": direction, "applicable": baseline is not None, "passed": passed}


def _retrieval_snapshot(report: dict) -> dict:
    if report.get("report_schema_version") != 1:
        raise ValueError("Expected retrieval report_schema_version 1")
    dataset_sha = _digest(report.get("dataset_sha256"), "dataset_sha256")
    if not isinstance(report.get("config"), dict) or not report["config"]:
        raise ValueError("Retrieval config must be recorded")
    if not isinstance(report.get("strategies"), dict) or not report["strategies"]:
        raise ValueError("Retrieval report must contain strategies")
    strategies = {}
    for name, strategy in report["strategies"].items():
        rows = strategy["cases"]
        if not rows or len({row["case_id"] for row in rows}) != len(rows):
            raise ValueError(f"Empty or duplicate case IDs in {name}")
        manifest = []
        answerable_count = unanswerable_count = complete = rejected = false_rejected = 0
        for row in rows:
            if type(row["answerable"]) is not bool or bool(row["gold"]) != row["answerable"]:
                raise ValueError(f"Invalid answerability/gold in {row['case_id']}")
            gold = row["gold"]
            selected = row["retrieved"]
            # Recompute from the actual text, not precomputed success booleans.
            all_evidence = all(any(
                chunk["chunk_id"] == item["chunk_id"] and item["quote"] in chunk["text"]
                for chunk in selected
            ) for item in gold)
            empty = not selected
            if row["answerable"]:
                answerable_count += 1
                complete += all_evidence
                false_rejected += empty
            else:
                unanswerable_count += 1
                rejected += empty
            manifest.append({"case_id": row["case_id"], "meeting_id": row["meeting_id"],
                             "answerable": row["answerable"],
                             # Chunk IDs/ordinals are implementation outputs, not labels.
                             "label_sha256": canonical_sha256([
                                 {key: item[key] for key in ("quote", "char_start", "char_end")}
                                 for item in gold
                             ])})
        metrics = {
            "case_count": len(rows), "answerable_count": answerable_count,
            "unanswerable_count": unanswerable_count,
            "all_evidence_hit_rate": complete / answerable_count if answerable_count else None,
            "unanswerable_rejection_rate": rejected / unanswerable_count if unanswerable_count else None,
            "answerable_false_rejection_rate": false_rejected / answerable_count if answerable_count else None,
        }
        for key, value in metrics.items():
            claimed = strategy["summary"].get(key)
            if claimed != value:
                raise ValueError(f"{name} summary disagrees with actual case text: {key}")
        strategies[name] = {"case_manifest": sorted(manifest, key=lambda row: row["case_id"]),
                            "metrics": metrics}
    return {"dataset_sha256": dataset_sha, "config_sha256": canonical_sha256(report["config"]),
            "strategies": strategies}


def create_retrieval_baseline(report: dict) -> dict:
    """Freeze measurements from an actual run. Never called by normal CI checks."""
    return {
        "schema_version": 1, "kind": "retrieval_regression_baseline",
        "created_at_utc": datetime.now(UTC).isoformat(),
        "source_report_sha256": canonical_sha256(report),
        "source_generated_at_utc": report.get("generated_at_utc"),
        "source_implementation": {key: report.get(key) for key in (
            "retriever_source_sha256", "evaluator_source_sha256", "python_version",
        )},
        "scope": "Exact-evidence retrieval regression on a visible synthetic fixture; not semantic agent quality or a held-out score.",
        "config": report.get("config"),
        **_retrieval_snapshot(report),
    }


def _check_retrieval(report: dict, baseline: dict) -> dict:
    if baseline.get("kind") != "retrieval_regression_baseline" or baseline.get("schema_version") != 1:
        raise ValueError("Expected a frozen retrieval_regression_baseline")
    current = _retrieval_snapshot(report)
    reasons = []
    for key in ("dataset_sha256", "config_sha256"):
        if current[key] != baseline.get(key):
            reasons.append(f"{key} differs from frozen baseline; compare the same dataset and config")
    if set(current["strategies"]) != set(baseline.get("strategies", {})):
        reasons.append("Strategy set differs from frozen baseline")
    checks = []
    for name, strategy in current["strategies"].items():
        previous = baseline.get("strategies", {}).get(name)
        if previous is None:
            continue
        if strategy["case_manifest"] != previous.get("case_manifest"):
            reasons.append(f"{name}: case IDs, answerability or labels differ from baseline")
            continue
        for metric, direction in RETRIEVAL_METRICS.items():
            checks.append(_comparison(
                f"{name}.{metric}", strategy["metrics"][metric],
                previous["metrics"][metric], direction,
            ))
    return {"status": "blocked" if reasons else (
        "passed" if checks and all(check["passed"] for check in checks) else "failed"
    ), "scope": "retrieval_only", "reasons": reasons, "checks": checks,
        "snapshot": current, "semantic_quality_verified": False}


def _semantic_snapshot(report: dict, annotations: list[dict] | None) -> tuple[dict, list[str]]:
    from meeting_agent.evaluation_review import summarize_report

    dataset_sha = _digest(report.get("dataset_sha256"), "dataset_sha256")
    config_sha = _digest(report.get("config_sha256"), "config_sha256")
    configuration = report.get("configuration")
    if not isinstance(configuration, dict) or canonical_sha256(configuration) != config_sha:
        raise ValueError("configuration must match config_sha256")
    plans = report.get("planned_evaluations", [])
    if not plans or type(report.get("planned_runs")) is not int or len(plans) != report["planned_runs"]:
        raise ValueError("All planned runs must be present in planned_evaluations")
    if any(plan.get("expected_type") not in {"answer", "actions", "clarify", "abstain"}
           for plan in plans):
        raise ValueError("Every planned evaluation must record expected_type")
    summary = summarize_report(report, annotations)
    reasons = []
    overall = summary["overall"]
    human = overall["semantic"]["human"]
    planned_count = report["planned_runs"]
    if overall["observed_runs"] != planned_count or overall["missing_runs"]:
        reasons.append("Some planned runs have not been observed; they remain in the denominator")
    if human["reviewed_runs"] != planned_count or human["missing_review_runs"]:
        reasons.append("Every planned run requires an imported human semantic review")
    if human["assessable_runs"] != planned_count:
        reasons.append("Every planned human review must be assessable")
    provenance = report.get("dataset_provenance") or {}
    if provenance.get("human_verified") is not True:
        reasons.append("Dataset source labels have not been verified by a human")
    unverified = []
    manifest = []
    reviews = []
    for row in report.get("cases", []):
        actual_mode = row.get("actual_retrieval_mode")
        requested_mode = row.get("retrieval_mode")
        diagnostics = (row.get("result") or {}).get("retrieval_diagnostics") or {}
        if (actual_mode != requested_mode or actual_mode not in {"bm25", "dense", "hybrid"}
                or ("actual_mode" in diagnostics and diagnostics["actual_mode"] != actual_mode)):
            reasons.append(f"{row['evaluation_id']}: actual retrieval mode is missing or contradicts the planned condition/diagnostics")
        review = row.get("source_review") or {}
        if (row.get("human_verified") is not True or review.get("decision") != "approved"
                or not isinstance(review.get("reviewer"), str) or not review["reviewer"].strip()
                or not isinstance(review.get("reviewed_at"), str) or not review["reviewed_at"].strip()):
            unverified.append(row["evaluation_id"])
        reviews.append({"evaluation_id": row["evaluation_id"], "source_review": review})
        if row.get("status") not in {
            "completed", "insufficient_evidence", "needs_review", "awaiting_approval", "failed",
        }:
            reasons.append(f"{row['evaluation_id']}: run has not reached a terminal evaluation state")
        plan = next(p for p in plans if p["evaluation_id"] == row["evaluation_id"])
        if plan["expected_type"] != row.get("expected", {}).get("type"):
            raise ValueError("Planned expected_type differs from observed expected.type")
    if unverified:
        reasons.append("Missing approved human source-label reviews: " + ", ".join(unverified))
    if (report.get("fake") is True or configuration.get("fake") is True
            or configuration.get("provider") == "fake"
            or overall["usage"]["fake_usage_records_excluded"]):
        reasons.append("Fake-provider runs are engineering checks and cannot pass semantic quality gates")
    rows_by_id = {row["evaluation_id"]: row for row in report.get("cases", [])}
    for plan in plans:
        row = rows_by_id.get(plan["evaluation_id"])
        manifest.append({**{key: plan[key] for key in (
            "evaluation_id", "case_id", "source_meeting_id", "group_id", "split",
            "retrieval_mode", "repetition", "expected_type",
        )}, "expected_sha256": canonical_sha256(row["expected"]) if row else None})
    return {
        "dataset_sha256": dataset_sha, "config_sha256": config_sha,
        "planned_runs": planned_count,
        "case_manifest": sorted(manifest, key=lambda row: row["evaluation_id"]),
        "summary": summary,
        "human_review_provenance": {
            "source_report_sha256": summary["report_sha256"],
            "annotations_sha256": canonical_sha256(annotations or []),
            "dataset_source_reviews_sha256": canonical_sha256(reviews),
            "reviewer_ids": sorted({row["reviewer_id"] for row in annotations or []
                                    if row.get("reviewer_type") == "human"}),
            "reviewed_runs": human["reviewed_runs"],
            "assessable_runs": human["assessable_runs"],
            "human_source_labels_verified": not unverified and provenance.get("human_verified") is True,
            "dataset_label_review_metadata": provenance.get("human_review_metadata"),
        },
    }, reasons


def create_semantic_baseline(report: dict, *, annotations: list[dict] | None = None) -> dict:
    """Require complete actual human source and output reviews before freezing quality."""
    snapshot, reasons = _semantic_snapshot(report, annotations)
    overall = snapshot["summary"]["overall"]
    if overall["engineering"]["passed"] != snapshot["planned_runs"]:
        reasons.append("Every planned run must pass all engineering hard constraints before freezing a baseline")
    if overall["failed_runs"] or overall["fallback_runs"]:
        reasons.append("Cannot freeze a semantic baseline containing failed or fallback executions")
    if reasons:
        raise ValueError("Semantic baseline is not ready: " + "; ".join(reasons))
    return {"schema_version": 2, "kind": "agent_end_to_end_baseline",
            "created_at_utc": datetime.now(UTC).isoformat(),
            "source_sha256": report.get("source_sha256"),
            "scope": "Human-reviewed task outcomes on the frozen dataset/config; provenance declarations are not identity authentication.",
            **snapshot}


def _check_semantic(report: dict, baseline: dict, *, annotations: list[dict] | None) -> dict:
    if baseline.get("kind") != "agent_end_to_end_baseline" or baseline.get("schema_version") != 2:
        raise ValueError("Expected a frozen agent_end_to_end_baseline with human review provenance")
    current, reasons = _semantic_snapshot(report, annotations)
    for key in ("dataset_sha256", "config_sha256", "planned_runs", "case_manifest"):
        if current[key] != baseline.get(key):
            reasons.append(f"{key} differs from frozen baseline")
    previous_provenance = baseline.get("human_review_provenance") or {}
    if (previous_provenance.get("reviewed_runs") != baseline.get("planned_runs")
            or previous_provenance.get("assessable_runs") != baseline.get("planned_runs")
            or not previous_provenance.get("reviewer_ids")
            or previous_provenance.get("human_source_labels_verified") is not True):
        reasons.append("Frozen baseline lacks complete human review provenance")
    summary = current["summary"]
    previous_summary = baseline["summary"]
    if (previous_summary["overall"]["engineering"]["passed"] != baseline["planned_runs"]
            or previous_summary["overall"]["engineering"]["pass_rate"] != 1):
        reasons.append("Frozen baseline does not pass all engineering hard constraints")
    previous_groups = {
        (item["retrieval_mode"], item["split"]): item
        for item in previous_summary["by_retrieval_mode_and_split"]
    }
    pairs = [("overall", summary["overall"], previous_summary["overall"])]
    for item in summary["by_retrieval_mode_and_split"]:
        key = (item["retrieval_mode"], item["split"])
        if key not in previous_groups:
            reasons.append(f"Missing frozen group: {key}")
        else:
            pairs.append(("/".join(key), item, previous_groups[key]))
    checks = []
    for name, group, previous in pairs:
        if group["planned_runs"] != previous["planned_runs"]:
            reasons.append(f"{name}: planned denominator differs from baseline")
        checks.append(_comparison(
            f"{name}.engineering.pass_rate", group["engineering"]["pass_rate"],
            previous["engineering"]["pass_rate"], "at_least",
        ))
        checks.append({"metric": f"{name}.engineering.all_planned_runs_passed",
                       "current": group["engineering"]["passed"],
                       "baseline": group["planned_runs"], "direction": "equal",
                       "passed": group["engineering"]["passed"] == group["planned_runs"]})
        for metric, direction in SEMANTIC_METRICS.items():
            checks.append(_comparison(
                f"{name}.human.{metric}", group["semantic"]["human"][metric],
                previous["semantic"]["human"][metric], direction,
            ))
        checks.extend([
            {"metric": f"{name}.failed_runs", "current": group["failed_runs"],
             "baseline": 0, "direction": "at_most", "passed": group["failed_runs"] == 0},
            {"metric": f"{name}.fallback_runs", "current": group["fallback_runs"],
             "baseline": 0, "direction": "at_most", "passed": group["fallback_runs"] == 0},
        ])
    status = "blocked" if reasons else (
        "passed" if checks and all(check["passed"] for check in checks) else "failed"
    )
    return {"status": status, "scope": "human_reviewed_end_to_end_regression",
            "reasons": reasons, "checks": checks, "snapshot": current,
            "semantic_quality_verified": status == "passed"}


def check_evaluation_gate(report: dict, baseline: dict, *, annotations: list[dict] | None = None) -> dict:
    """Return a machine-readable gate result. Missing evidence never yields green."""
    try:
        if not isinstance(report, dict) or not isinstance(baseline, dict):
            raise ValueError("Report and baseline must be JSON objects")
        if report.get("kind") == "agent_end_to_end_evaluation":
            result = _check_semantic(report, baseline, annotations=annotations)
        else:
            result = _check_retrieval(report, baseline)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        result = {"status": "blocked", "scope": "invalid_or_incomplete_evaluation",
                  "reasons": [str(exc)], "checks": [], "semantic_quality_verified": False}
    return {"schema_version": 1, "kind": "evaluation_regression_gate",
            "generated_at_utc": datetime.now(UTC).isoformat(), **result}
