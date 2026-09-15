"""Export blind packets, import honest reviewer annotations, and summarize frozen runs.

Example: PYTHONPATH=src python scripts/review_agent_eval.py export report.json --output packet
Only share packet/blind with reviewers; packet/private contains identifying conditions.
"""

import argparse
import json
from pathlib import Path

from meeting_agent.evaluation_review import (
    export_review,
    import_annotations,
    paired_meeting_bootstrap,
    summarize_report,
)


def _read(path):
    return json.loads(path.read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export", help="Generate randomized blind review packet")
    export.add_argument("report", type=Path)
    export.add_argument("--output", type=Path, required=True)
    ingest = sub.add_parser("import", help="Validate annotations from their actual producer")
    ingest.add_argument("report", type=Path)
    ingest.add_argument("--annotations", type=Path, required=True)
    ingest.add_argument("--key", type=Path, required=True)
    ingest.add_argument("--reviewer-type", choices=["human", "agent"], required=True,
                        help="Actual producer; automated/agent judgments MUST use agent")
    ingest.add_argument("--reviewer-id", required=True)
    ingest.add_argument("--output", type=Path, required=True)
    summary = sub.add_parser("summary", help="Separate automatic, human and agent metrics")
    summary.add_argument("report", type=Path)
    summary.add_argument("--annotations", type=Path, help="Imported normalized JSON annotations")
    summary.add_argument("--output", type=Path, required=True)
    bootstrap = sub.add_parser("bootstrap", help="Paired differences with meeting-group resampling")
    bootstrap.add_argument("report", type=Path)
    bootstrap.add_argument("--annotations", type=Path, required=True)
    bootstrap.add_argument("--mode-a", required=True)
    bootstrap.add_argument("--mode-b", required=True)
    bootstrap.add_argument("--reviewer-type", choices=["human", "agent"], default="human")
    bootstrap.add_argument("--split")
    bootstrap.add_argument("--iterations", type=int, default=2000)
    bootstrap.add_argument("--seed", type=int, default=0)
    bootstrap.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise ValueError("Refusing to overwrite existing review artifacts")
        report = _read(args.report)
        if args.command == "export":
            result = export_review(report, args.output)
        elif args.command == "import":
            result = import_annotations(report, args.annotations, args.key,
                                        reviewer_type=args.reviewer_type, reviewer_id=args.reviewer_id)
        elif args.command == "summary":
            result = summarize_report(report, args.annotations)
        else:
            result = paired_meeting_bootstrap(report, args.annotations, args.mode_a, args.mode_b,
                                              iterations=args.iterations, seed=args.seed,
                                              reviewer_type=args.reviewer_type, split=args.split)
        if args.command != "export":
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        print(json.dumps({"command": args.command, "output": str(args.output),
                          **(result if args.command == "export" else {})}, ensure_ascii=False))
        return 0
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(2, f"Review error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
