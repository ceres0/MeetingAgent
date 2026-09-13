"""Run a small, explicit public/synthetic suite using the configured real model."""

import argparse
import hashlib
import json
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from meeting_agent.config import Settings
from meeting_agent.model_evaluation import check_case
from meeting_agent.provider import make_model
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--max-cases", default=20, type=int)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Refusing to overwrite an existing model evaluation report.")
    raw = args.dataset.read_bytes()
    dataset = json.loads(raw)
    if not 0 < len(dataset["cases"]) <= args.max_cases <= 30:
        raise SystemExit("Explicit small suite required (1-30 cases).")
    meetings = {m["meeting_id"]: m for m in dataset["meetings"]}
    if len(meetings) != len(dataset["meetings"]) or len({c["case_id"] for c in dataset["cases"]}) != len(dataset["cases"]):
        raise SystemExit("Duplicate meeting/case IDs.")
    if any(m.get("visibility") not in {"public", "synthetic"} for m in meetings.values()):
        raise SystemExit("This evaluator accepts only explicitly public or synthetic source meetings.")
    if any(c["meeting_id"] not in meetings for c in dataset["cases"]):
        raise SystemExit("Case references a missing meeting.")
    settings = Settings()
    if settings.provider != "deepseek":
        raise SystemExit("Real provider required; no silent fake fallback.")
    root = Path(__file__).resolve().parents[1]
    report = {"kind": "real_model_acceptance_not_blind_benchmark", "created_at": datetime.now(UTC).isoformat(),
              "dataset_id": dataset["dataset_id"], "dataset_sha256": hashlib.sha256(raw).hexdigest(),
              "model": settings.model, "provider": settings.provider,
              "thinking": settings.thinking, "reasoning_effort": settings.reasoning_effort,
              "max_output_tokens": settings.max_output_tokens, "max_context_chars": settings.max_context_chars,
              "timeout_seconds": settings.llm_timeout_seconds, "python": platform.python_version(),
              "source_sha256": {name: hashlib.sha256((root / "src/meeting_agent" / name).read_bytes()).hexdigest()
                                for name in ["provider.py", "prompts.py", "workflow.py", "retrieval.py", "validation.py", "model_evaluation.py"]},
              "planned_cases": len(dataset["cases"]), "cases": [], "complete": False,
              "limitations": dataset.get("limitations", []) + [
                  "Observable contract checks and semantic review are separate. Keyword hits do not prove factual accuracy.",
                  "No proposal is approved; public source labels are not inserted into model context.",
                  "This is a small diagnostic acceptance suite, not a blind population benchmark."]}
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def persist():
        temp = args.output.with_suffix(".tmp")
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        temp.replace(args.output)

    persist()
    with TemporaryDirectory(prefix="decisionops-model-eval-") as temporary:
        store = Store(Path(temporary) / "business.db")
        mapping = {key: store.create_meeting("evaluation", MeetingInput.model_validate({
            field: value[field] for field in ["title", "meeting_date", "transcript"]
        })) for key, value in meetings.items()}
        flow = Workflow(store, make_model(settings), Path(temporary) / "checkpoints.db",
                        max_context_chars=settings.max_context_chars)
        consecutive_failures = 0
        try:
            for case in dataset["cases"]:
                started = time.monotonic()
                run = flow.start("evaluation", RunRequest(meeting_id=mapping[case["meeting_id"]]["meeting_id"],
                    question=case["question"], mode=case.get("mode", "qa")))
                audit = check_case(case, run, len(store.list_tasks("evaluation")))
                row = {"case_id": case["case_id"], "source_meeting_id": case["meeting_id"],
                       "question": case["question"], "mode": case.get("mode", "qa"),
                       "expected": case["expected"], "status": run["status"],
                       "latency_ms": round((time.monotonic()-started)*1000, 2),
                       "error": run.get("error"), "result": run.get("result"), "audit": audit}
                report["cases"].append(row)
                persist()
                print(json.dumps({"case_id": row["case_id"], "status": row["status"],
                                  "automatic_passed": audit["automatic_passed"], "latency_ms": row["latency_ms"]}), flush=True)
                consecutive_failures = consecutive_failures + 1 if run["status"] == "failed" else 0
                if consecutive_failures >= 2:
                    report["stop_reason"] = "two_consecutive_provider_or_workflow_failures"
                    break
        finally:
            flow.close()
            store.close()
    report["complete"] = len(report["cases"]) == report["planned_cases"]
    report["automatic_passed"] = sum(c["audit"]["automatic_passed"] for c in report["cases"])
    report["semantic_review_status"] = "pending_independent_review"
    persist()
    print(f"Report: {args.output}")
    return 0 if report["complete"] and report["automatic_passed"] == report["planned_cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
