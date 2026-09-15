"""Archive a frozen evaluation report or append an independent review revision."""

import argparse
import json
from pathlib import Path

from meeting_agent.evaluation_archive import archive_evaluation


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--round-id", required=True)
    parser.add_argument("--change-note", required=True, help="Public description; omit original excerpts")
    parser.add_argument("--effect-note", help="Public interpretation; distinguish measured results from hypotheses")
    parser.add_argument("--archive-root", type=Path, default=Path("data/local/evaluation-archives"))
    parser.add_argument("--summary-root", type=Path, default=Path("reports/evaluation-rounds"))
    parser.add_argument("--source-snapshot", type=Path)
    parser.add_argument("--source-file", action="append", dest="source_files",
                        help="Explicit relative .py/.yaml/.yml path; default: report source hashes")
    parser.add_argument("--annotations", type=Path, help="Imported normalized annotations JSON")
    parser.add_argument("--comparison", type=Path)
    parser.add_argument("--review-summary", type=Path)
    parser.add_argument("--attachment", action="append", default=[], metavar="NAME=PATH",
                        help="Explicit private .json/.jsonl/.md attachment; never an entire directory")
    parser.add_argument("--failure-reason", help="Private attempt error; marks the attempt failed")
    args = parser.parse_args()
    attachments = {}
    for item in args.attachment:
        if "=" not in item:
            parser.error("--attachment requires NAME=PATH")
        name, path = item.split("=", 1)
        if name in attachments:
            parser.error("Duplicate attachment name")
        attachments[name] = Path(path)
    result = archive_evaluation(
        args.report, args.dataset, round_id=args.round_id, change_note=args.change_note,
        effect_note=args.effect_note, archive_root=args.archive_root, summary_root=args.summary_root,
        source_snapshot=args.source_snapshot, source_files=args.source_files,
        annotations_path=args.annotations, comparison_path=args.comparison,
        review_summary_path=args.review_summary, attachments=attachments,
        failure_reason=args.failure_reason,
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
