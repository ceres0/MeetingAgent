"""Run paired Jev reviewer/workflow experiments without approving any action."""

import argparse
from pathlib import Path

from meeting_agent.config import Settings
from meeting_agent.jev_evaluation import run_jev_evaluation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--suite", choices=("review", "end-to-end"), default="review")
    parser.add_argument("--arms", default="off,cascade", help="Comma-separated off,shadow,cascade; off required")
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--order-seed", type=int, default=0)
    parser.add_argument("--max-cases", type=int, default=100)
    parser.add_argument("--max-runs", type=int, default=400)
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--runtime-dir", type=Path)
    parser.add_argument("--stop-after-failures", type=int, default=4)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--fixture", action="store_true", help="Offline report/workflow plumbing only; no value or speed claims")
    parser.add_argument("--plan-only", action="store_true", help="Freeze inputs and trial order; no provider or retrieval calls")
    parser.add_argument("--generation-input-usd-per-million", type=float, help="Optional flat generation input price; estimated billing only")
    parser.add_argument("--generation-output-usd-per-million", type=float, help="Optional flat generation output price; both prices required")
    args = parser.parse_args()
    try:
        report = run_jev_evaluation(args.dataset, args.output, Settings(), suite=args.suite,
            arms=args.arms.split(","), repetitions=args.repetitions, order_seed=args.order_seed,
            max_cases=args.max_cases, max_runs=args.max_runs, case_ids=args.case_id,
            runtime_dir=args.runtime_dir, stop_after_failures=args.stop_after_failures,
            resume=args.resume, fixture=args.fixture, plan_only=args.plan_only,
            generation_input_usd_per_million=args.generation_input_usd_per_million,
            generation_output_usd_per_million=args.generation_output_usd_per_million)
    except ValueError as error:
        parser.error(str(error))
    print(f"Report: {args.output}; adoption conclusion: {report['summary']['adoption_conclusion']}.")
    return 0 if args.plan_only or (report["complete"] and all(
        arm["errors"] == 0 for arm in report["summary"]["arms"].values())) else 1


if __name__ == "__main__":
    raise SystemExit(main())
