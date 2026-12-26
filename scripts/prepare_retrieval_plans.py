"""Freeze question-only plans once, with provider usage and explicit failures."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import _load_dataset
from meeting_agent.provider import DeepSeekModel
from meeting_agent.schemas import Plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data, dataset_hash = _load_dataset(args.dataset)
    settings = Settings().model_copy(update={"thinking": "disabled", "max_output_tokens": 2048})
    root = Path(__file__).resolve().parents[1]
    identity = {
        "dataset_sha256": dataset_hash, "provider": "deepseek", "model": settings.model,
        "thinking": settings.thinking, "max_output_tokens": settings.max_output_tokens,
        "source_sha256": {name: hashlib.sha256((root / "src/meeting_agent" / name).read_bytes()).hexdigest()
                          for name in ("provider.py", "prompts.py", "schemas.py")},
        "input_policy": "Only question and mode=qa reach the planner; no transcript or gold.",
    }
    if args.output.exists():
        report = json.loads(args.output.read_text())
        if report["identity"] != identity:
            raise ValueError("Existing plans have another frozen identity")
    else:
        report = {"identity": identity, "started_at": datetime.now(UTC).isoformat(),
                  "status": "running", "cases": []}
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def save():
        temporary = args.output.with_suffix(".tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        temporary.replace(args.output)

    model = DeepSeekModel(settings)
    completed = {row["case_id"] for row in report["cases"]}
    failures = 0
    save()
    for case in data["cases"]:
        if case["case_id"] in completed:
            continue
        row = {"case_id": case["case_id"], "question_sha256": hashlib.sha256(case["question"].encode()).hexdigest()}
        try:
            value, usage = model.complete("plan", {"question": case["question"], "mode": "qa"})
            row.update({"status": "ok", "plan": Plan.model_validate(value).model_dump()})
            failures = 0
        except Exception as error:
            usage = getattr(error, "usage", {})
            row.update({"status": "error", "error_class": type(error).__name__})
            failures += 1
        row["usage"] = {key: usage[key] for key in (
            "provider", "model", "input_tokens", "output_tokens", "requests", "schema_retries",
            "transport_retries", "unknown_usage", "latency_ms", "finish_reasons",
        ) if key in usage}
        report["cases"].append(row)
        save()
        print(f"Question plan {len(report['cases'])}/{len(data['cases'])}: {row['status']}", flush=True)
        if failures >= 3:
            break
    report["status"] = ("completed" if len(report["cases"]) == len(data["cases"])
                        and all(row["status"] == "ok" for row in report["cases"]) else "incomplete_or_failed")
    report["completed_at"] = datetime.now(UTC).isoformat()
    save()
    print(json.dumps({"output": str(args.output), "status": report["status"]}))
    if report["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
