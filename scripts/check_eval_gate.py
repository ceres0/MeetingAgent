"""Compare an evaluation with its frozen baseline; never update thresholds implicitly."""

import argparse
import json
from pathlib import Path

from meeting_agent.evaluation_gate import check_evaluation_gate, create_retrieval_baseline


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--annotations", type=Path)
    parser.add_argument("--output", type=Path, default=Path("reports/evaluation-gate.json"))
    parser.add_argument("--create-baseline", action="store_true",
                        help="Explicitly freeze an actual report into a NEW baseline file")
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text())
        if not isinstance(report, dict):
            raise ValueError("Report must be a JSON object")
        annotations = json.loads(args.annotations.read_text()) if args.annotations else None
        if args.create_baseline:
            if report.get("kind") == "agent_end_to_end_evaluation":
                from meeting_agent.evaluation_gate import create_semantic_baseline

                baseline = create_semantic_baseline(report, annotations=annotations)
            else:
                baseline = create_retrieval_baseline(report)
            args.baseline.parent.mkdir(parents=True, exist_ok=True)
            # Exclusive creation makes changing a baseline a deliberate versioned act.
            with args.baseline.open("x", encoding="utf-8") as stream:
                stream.write(json.dumps(baseline, ensure_ascii=False, indent=2) + "\n")
            print(json.dumps({"status": "created", "baseline": str(args.baseline)}))
            return 0
        baseline = json.loads(args.baseline.read_text())
        result = check_evaluation_gate(report, baseline, annotations=annotations)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = {"schema_version": 1, "kind": "evaluation_regression_gate",
                  "status": "blocked", "reasons": [str(exc)], "checks": [],
                  "semantic_quality_verified": False}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"status": result["status"], "report": str(args.output),
                      "reasons": result.get("reasons", []),
                      "failed_checks": [item for item in result.get("checks", [])
                                        if not item["passed"]]}, ensure_ascii=False))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
