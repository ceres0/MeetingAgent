"""Run/resume a bounded public or synthetic end-to-end evaluation matrix."""

import argparse
import hashlib
from pathlib import Path

from meeting_agent.agent_evaluation import run_evaluation
from meeting_agent.config import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--modes", default="bm25", help="Comma-separated bm25,dense,hybrid")
    parser.add_argument("--split", default="all")
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--max-cases", type=int, default=100)
    parser.add_argument("--max-runs", type=int, default=300)
    parser.add_argument("--order-seed", type=int, default=0)
    parser.add_argument("--runtime-dir", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--fake", action="store_true", help="Explicit workflow test; no semantic score")
    parser.add_argument("--plan-only", action="store_true", help="Freeze the matrix without any model or vector calls")
    parser.add_argument("--allow-fallback", action="store_true", help="Record actual fallback; strict by default")
    parser.add_argument("--stop-after-failures", type=int, default=2)
    parser.add_argument("--round-id", help="Stable archive round ID; defaults to output-path identity")
    parser.add_argument("--change-note", default="未声明相对上一轮的改动；以本轮冻结源码和配置为准。")
    parser.add_argument("--archive-root", type=Path, default=Path("data/local/evaluation-archives"))
    parser.add_argument("--archive-summary-root", type=Path, default=Path("reports/evaluation-rounds"))
    args = parser.parse_args()
    try:
        report = run_evaluation(args.dataset, args.output, Settings(),
            modes=args.modes.split(","), split=args.split, case_ids=args.case_id,
            repetitions=args.repetitions, max_cases=args.max_cases, max_runs=args.max_runs,
            order_seed=args.order_seed, runtime_dir=args.runtime_dir, resume=args.resume,
            fake=args.fake, allow_fallback=args.allow_fallback, stop_after_failures=args.stop_after_failures,
            plan_only=args.plan_only,
            archive_round_id=args.round_id or "eval-" + hashlib.sha256(str(args.output.resolve()).encode()).hexdigest()[:16],
            archive_change_note=args.change_note, archive_root=args.archive_root,
            archive_summary_root=args.archive_summary_root)
    except ValueError as error:
        parser.error(str(error))
    print(f"Report: {args.output}; semantic review remains separate.")
    return 0 if args.plan_only or (report["complete"] and report["summary"]["automatic_passed"] == report["planned_runs"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
