"""Compare fully reviewed, same-input evaluation rounds without overwriting artifacts."""

import argparse
import json
from pathlib import Path

from meeting_agent.evaluation_comparison import compare_evaluations


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["baseline", "candidate", "baseline-annotations", "candidate-annotations", "output"]:
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--reviewer-type", choices=["human", "agent"], default="agent")
    parser.add_argument("--iterations", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("Refusing to overwrite an existing comparison artifact")
        comparison = compare_evaluations(
            args.baseline, args.candidate, args.baseline_annotations, args.candidate_annotations,
            reviewer_type=args.reviewer_type, iterations=args.iterations, seed=args.seed,
        )
        serialized = json.dumps(comparison, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation also rejects a file created between validation and write.
        with args.output.open("x") as handle:
            handle.write(serialized)
        print(json.dumps({"output": str(args.output), "paired_runs": comparison["metric_scope"]["paired_runs"],
                          "complete_task_rate_difference": comparison["complete_task_rate_difference"]},
                         ensure_ascii=False))
        return 0
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(2, f"Comparison error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
