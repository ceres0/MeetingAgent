"""Diagnose retrieval or end-to-end evaluation reports without model calls."""

import argparse
import hashlib
import json
from pathlib import Path

from meeting_agent.evaluation_diagnostics import analyze_report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, help="Authoritative fixture for source offsets and candidates")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, help="Imported normalized review annotations JSON")
    parser.add_argument("--include-quotes", action="store_true", help="Include source quotes; keep private fixtures local")
    parser.add_argument("--no-dev-ablations", action="store_true", help="Diagnose only; skip fixed generic dev ablations")
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    dataset = json.loads(args.dataset.read_text()) if args.dataset else None
    dataset_digest = hashlib.sha256(args.dataset.read_bytes()).hexdigest() if args.dataset else None
    expected_digest = report.get("dataset_sha256") or report.get("dataset", {}).get("sha256")
    if args.dataset and expected_digest and dataset_digest != expected_digest:
        raise ValueError("Dataset SHA256 does not match the frozen evaluation input")
    annotations = json.loads(args.annotations.read_text()) if args.annotations else None
    diagnosis = analyze_report(report, dataset, include_quotes=args.include_quotes,
                               run_dev_ablations=not args.no_dev_ablations, annotations=annotations)
    diagnosis["inputs"] = {
        "report": str(args.report), "report_sha256": hashlib.sha256(args.report.read_bytes()).hexdigest(),
        "dataset": str(args.dataset) if args.dataset else None,
        "dataset_sha256": dataset_digest,
        "include_quotes": args.include_quotes, "run_dev_ablations": not args.no_dev_ablations,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(diagnosis, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"output": str(args.output), "summary": diagnosis["summary"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
