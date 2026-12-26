"""Freeze, execute, review and compare bounded Agent journey experiments."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from meeting_agent.agent_evaluation import _save  # noqa: E402
from meeting_agent.config import Settings  # noqa: E402
from meeting_agent.journey_evaluation import run_journey_evaluation  # noqa: E402
from meeting_agent.journey_metrics import compare_arms, summarize_journeys  # noqa: E402
from meeting_agent.journey_review import (  # noqa: E402
    export_review,
    import_reviews,
    summarize_reviews,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run"):
        child = commands.add_parser(name)
        child.add_argument("--dataset", type=Path, default=ROOT / "data/eval/journey-v1.json")
        child.add_argument("--output", type=Path, required=True, help="Fresh directory, or identical existing directory with --resume")
        child.add_argument("--live", action="store_true", help="Use the configured real model (otherwise offline FakeModel)")
        child.add_argument("--resume", action="store_true")
        child.add_argument("--case", dest="cases", action="append")
        child.add_argument("--arms", default="direct,workflow")
        child.add_argument("--repetitions", type=int, default=2)
        child.add_argument("--max-requests", type=int, default=60)
        child.add_argument("--max-seconds", type=int, default=1200)
        child.add_argument("--seed", type=int, default=20261009)
    child = commands.add_parser("export-review")
    child.add_argument("--report", type=Path, required=True)
    child.add_argument("--dataset", type=Path, required=True)
    child.add_argument("--output", type=Path, required=True)
    child = commands.add_parser("import-review")
    child.add_argument("--report", type=Path, required=True)
    child.add_argument("--key", type=Path, required=True)
    child.add_argument("--annotations", type=Path, required=True)
    child.add_argument("--reviewer-type", choices=("human", "agent"), required=True)
    child.add_argument("--reviewer-id", required=True)
    child.add_argument("--output", type=Path, required=True)
    child = commands.add_parser("summary")
    child.add_argument("--report", type=Path, required=True)
    child.add_argument("--reviews", type=Path, action="append", default=[])
    child.add_argument("--assessment-source", choices=("human", "agent", "oracle"), default="agent")
    child.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command in {"plan", "run"}:
        settings = Settings() if args.live else Settings(_env_file=None, provider="fake")
        report = run_journey_evaluation(args.dataset, args.output, settings, fake=not args.live,
            repetitions=args.repetitions, arms=tuple(args.arms.split(",")), case_ids=args.cases,
            max_requests=args.max_requests, max_seconds=args.max_seconds, seed=args.seed,
            plan_only=args.command == "plan", resume=args.resume)
        print(json.dumps({"report": str(args.output / "report.json"), "status": report["status"],
                          "planned_trials": len(report["manifest"]["planned_trials"]),
                          "recorded_trials": len(report["trials"]),
                          "semantic_review": "pending_independent_review"}, ensure_ascii=False))
        return 0 if args.command == "plan" or all(row["execution_status"] == "completed" for row in report["trials"]) else 2
    report = json.loads(args.report.read_text())
    if args.command == "export-review":
        result = export_review(report, json.loads(args.dataset.read_text()), args.output)
    else:
        if args.output.exists():
            raise ValueError("output exists; preserve previous review/summary")
        if args.command == "import-review":
            result = import_reviews(report, args.key, args.annotations,
                                    reviewer_type=args.reviewer_type, reviewer_id=args.reviewer_id)
        else:
            reviews = [json.loads(path.read_text()) for path in args.reviews]
            result = {"metrics": summarize_journeys(report, reviews, assessment_source=args.assessment_source),
                      "reviews": summarize_reviews(report, reviews)}
            try:
                result["paired_arms"] = compare_arms(report, review_artifacts=reviews, assessment_source=args.assessment_source)
            except ValueError as error:
                result["paired_arms"] = {"status": "blocked_incomplete_or_incomparable", "reason": str(error)}
        _save(args.output, result)
    print(json.dumps({"output": str(args.output), "command": args.command}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
