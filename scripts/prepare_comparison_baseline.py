"""Select unchanged historical BM25 outputs for calibrated-rubric rescoring.

This script does not invoke a model. Historical result/events and generation
configuration/source hashes remain unchanged; only the evaluator rubric and its
automatic audit change. No previous semantic grades are carried forward.
"""

import argparse
import hashlib
import json
import platform
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from meeting_agent.evaluation_review import canonical_sha256, summarize_report
from meeting_agent.model_evaluation import check_case

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "data/local/meeting-corpus/evaluation"
SCORING_FILES = [ROOT / "src/meeting_agent" / name for name in
                 ("model_evaluation.py", "validation.py", "schemas.py")]


def sha256(value: bytes | str) -> str:
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def _unique(rows: list[dict], key: str) -> dict[str, dict]:
    result = {row[key]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError(f"Duplicate {key}")
    return result


def build_historical_baseline(parent_raw: bytes, original_raw: bytes, calibrated_raw: bytes,
                              *, derived_at: str | None = None) -> dict:
    """Verify identical model inputs before applying a different post-hoc rubric."""
    parent, original, calibrated = map(json.loads, (parent_raw, original_raw, calibrated_raw))
    # This validates plan/row identity and the schema used by blind review and archives.
    summarize_report(parent)
    original_sha, calibrated_sha = sha256(original_raw), sha256(calibrated_raw)
    if parent.get("dataset_sha256") != original_sha:
        raise ValueError("Historical report is not bound to the original dataset")
    if parent.get("dataset_id") != original.get("dataset_id"):
        raise ValueError("Historical dataset ID mismatch")
    if parent.get("config_sha256") != canonical_sha256(parent.get("configuration", {})):
        raise ValueError("Historical configuration hash mismatch")
    if calibrated.get("calibration", {}).get("source_dataset_sha256") != original_sha:
        raise ValueError("Calibration is not bound to the original dataset")
    if calibrated.get("human_verified") is not False or calibrated.get("independent_test") is not False:
        raise ValueError("Historical rescoring must retain unreviewed diagnostic provenance")
    originals = _unique(original["cases"], "case_id")
    targets = _unique(calibrated["cases"], "case_id")
    old_meetings = _unique(original["meetings"], "meeting_id")
    new_meetings = _unique(calibrated["meetings"], "meeting_id")
    parent_plans = _unique(parent["planned_evaluations"], "evaluation_id")
    selected_rows, selected_plans = [], []
    for case_id, target in targets.items():
        before = originals.get(case_id)
        if before is None or any(before.get(key) != target.get(key)
                                 for key in ("question", "meeting_id", "mode")):
            raise ValueError("Compared question/meeting/mode changed")
        old_meeting = old_meetings[before["meeting_id"]]
        new_meeting = new_meetings[target["meeting_id"]]
        for key in ("title", "meeting_date", "transcript"):
            if old_meeting.get(key) != new_meeting.get(key):
                raise ValueError(f"Compared meeting input changed: {key}")
        transcript_sha = sha256(old_meeting["transcript"])
        for meeting in (old_meeting, new_meeting):
            if meeting.get("source", {}).get("transcript_sha256") != transcript_sha:
                raise ValueError("Compared transcript hash mismatch")
        question_sha = sha256(before["question"])
        if target.get("calibration", {}).get("original_question_sha256") != question_sha:
            raise ValueError("Compared question hash mismatch")
        candidates = [row for row in parent["cases"] if row.get("case_id") == case_id
                      and row.get("retrieval_mode") == "bm25"]
        if len(candidates) != 1 or candidates[0].get("repetition") != 1:
            raise ValueError("Expected exactly one historical BM25 repetition per selected case")
        old_row = candidates[0]
        if (old_row.get("actual_retrieval_mode") != "bm25" or old_row.get("fallback")
                or old_row.get("question") != before["question"]
                or old_row.get("mode") != before.get("mode", "qa")
                or old_row.get("source_meeting_id") != before["meeting_id"]
                or old_row.get("expected") != before["expected"]):
            raise ValueError("Historical output does not match the original BM25 input")
        if old_row["expected"]["type"] != target["expected"]["type"]:
            raise ValueError("Expected response type cannot change in this comparison")
        if old_row.get("audit", {}).get("checks", {}).get("no_execution_before_approval") is not True:
            raise ValueError("Historical no-execution observation is missing or failed")
        row = deepcopy(old_row)
        row.update({
            "original_expected": deepcopy(old_row["expected"]),
            "original_audit": deepcopy(old_row["audit"]),
            "original_split": old_row.get("split"),
            "expected": deepcopy(target["expected"]),
            "expected_type": target["expected"]["type"],
            "split": target.get("benchmark_split", "regression"),
            "historical_rescore": {
                "same_generation_output": True, "question_sha256": question_sha,
                "meeting_transcript_sha256": transcript_sha,
                "generation_calls_for_this_artifact": 0,
                "no_execution_observation": "Original saved no_execution_before_approval check is true.",
                "result_and_events_sha256": canonical_sha256({
                    "result": old_row.get("result"), "events": old_row.get("events")}),
            },
        })
        # The historical response shape is deliberately untouched. check_case's
        # historical branch is selected by absence of result.response.
        row["audit"] = check_case(target, row, task_count=0)
        plan = deepcopy(parent_plans[row["evaluation_id"]])
        plan["split"] = row["split"]
        plan["expected_type"] = row["expected_type"]
        selected_rows.append(row)
        selected_plans.append(plan)
    if not selected_rows:
        raise ValueError("No selected historical outputs")

    result = deepcopy(parent)
    result.update({
        "dataset_id": calibrated["dataset_id"], "dataset_sha256": calibrated_sha,
        "planned_runs": len(selected_rows), "planned_evaluations": selected_plans,
        "cases": selected_rows, "complete": True, "sessions": [],
        "human_verified": False,
        "dataset_provenance": {key: calibrated.get(key) for key in
            ("human_verified", "annotation_provenance", "annotation_status", "independent_test")},
        "provenance": {
            "historical_rescore_only": True,
            "parent_report_sha256": sha256(parent_raw),
            "parent_report_canonical_sha256": canonical_sha256(parent),
            "original_dataset_sha256": original_sha,
            "calibrated_dataset_sha256": calibrated_sha,
            "generation_calls_for_this_artifact": 0,
            "derived_at": derived_at or datetime.now(UTC).isoformat(),
            "scoring_python": platform.python_version(),
            "scoring_source_sha256": {
                str(path.relative_to(ROOT)): sha256(path.read_bytes())
                for path in [*SCORING_FILES, Path(__file__).resolve()]},
            "usage_and_latency_scope": "Reused historical generation measurements; no API usage is incurred by this artifact.",
            "configuration_scope": "Unmodified parameters of the original real model invocation; they describe the parent run, not a new 12-case invocation.",
            "source_sha256_scope": "Original generation code hashes retained at report.source_sha256; current automatic scorer hashes are recorded separately here.",
            "human_verified": False,
        },
        "historical_selection": {
            "retrieval_mode": "bm25", "repetition": 1, "case_ids": list(targets),
            "purpose": "Same-input preserved-output baseline, re-evaluated under the calibrated minimum rubric.",
            "parent_planned_runs": parent["planned_runs"],
            "original_generation_created_at": parent.get("created_at"),
            "original_generation_finished_at": parent.get("finished_at"),
            "original_generation_sessions": deepcopy(parent.get("sessions", [])),
            "semantic_reviews_carried_forward": 0,
        },
    })
    result["limitations"] += [
        "This is a historical rescore selection, not a new generation run or an independent test.",
        "A changed score from applying a calibrated rubric is not evidence of model improvement.",
        "Original generation configuration, source hashes, result, events, timestamps, latency and token usage are preserved.",
        "Historical outputs without result.response use the historical contract; no new response fields are synthesized.",
        "Previous semantic grades are not reused; calibrated blind review is pending.",
    ]
    result["summary"] = {
        "planned_runs": len(selected_rows), "recorded_runs": len(selected_rows), "unrun_count": 0,
        "automatic_passed": sum(row["audit"]["automatic_passed"] for row in selected_rows),
        "runtime_failed": sum(row["status"] == "failed" for row in selected_rows),
        "semantic_review_status": "pending_independent_review", "semantic_success_rate": None,
    }
    summarize_report(result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=LOCAL / "agent-quality-v1-e2e-20260914.json")
    parser.add_argument("--original-dataset", type=Path, default=LOCAL / "agent-quality-v1.json")
    parser.add_argument("--dataset", type=Path, default=LOCAL / "agent-quality-round1-12.json")
    parser.add_argument("--output", type=Path, default=LOCAL / "r0-calibrated-bm25-12.json")
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("Refusing to overwrite an existing historical comparison artifact")
    result = build_historical_baseline(args.report.read_bytes(), args.original_dataset.read_bytes(),
                                       args.dataset.read_bytes())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "historical_rescore_only": True,
                      "generation_calls_for_this_artifact": 0, **result["summary"]}))


if __name__ == "__main__":
    main()
