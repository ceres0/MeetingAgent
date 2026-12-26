"""Prepare an unscored, name-blinded source-evidence review packet for a human."""

import argparse
import hashlib
import json
from pathlib import Path

from meeting_agent.hybrid_evaluation import _load_dataset


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.output_dir.exists():
        raise ValueError("Use a new review directory; never overwrite human decisions")
    dataset, digest = _load_dataset(args.dataset)
    report = json.loads(args.report.read_text())
    if report["status"] != "completed" or report["dataset"]["sha256"] != digest:
        raise ValueError("Review requires a complete report with exactly matching source dataset")
    sources = {source["meeting_id"]: source for source in dataset["meetings"]}
    records = {row["case_id"]: row for row in report["cases"]}
    rows, key = [], {}
    for case in dataset["cases"]:
        record = records[case["case_id"]]
        names = sorted(record["arms"])
        if len(names) != 2:
            raise ValueError("This review packet expects exactly two source-evidence systems")
        if int(hashlib.sha256(case["case_id"].encode()).hexdigest()[-1], 16) % 2:
            names.reverse()
        source = sources[case["meeting_id"]]
        contexts = {}
        for system, name in zip(("A", "B"), names, strict=True):
            arm = record["arms"][name]
            if arm["status"] != "ok":
                raise ValueError("Failed systems must be reviewed as failures in a separate packet")
            contexts[system] = []
            for evidence in arm["evidence"]:
                start, end = evidence["char_start"], evidence["char_end"]
                text = source["transcript"][start:end]
                if hashlib.sha256(text.encode()).hexdigest() != evidence["text_sha256"]:
                    raise ValueError("Returned evidence source hash mismatch")
                contexts[system].append({"char_start": start, "char_end": end, "text": text})
        facts = case["expected"].get("required_facts", [])
        rows.append({"case_id": case["case_id"], "meeting_id": case["meeting_id"],
                     "question": case["question"], "source_sha256": source["transcript_sha256"],
                     "reference_status": "agent_authored_source_checked_not_human_verified",
                     "reference_gold_spans": case["expected"]["gold_spans"],
                     "reference_facts": facts, "evidence_systems": contexts,
                     "review": {"status": "pending", "reviewer": None,
                                "required_facts_valid_for_question": None,
                                "systems": {system: {"all_required_facts_supported": None,
                                    "equivalent_evidence_not_in_gold": [], "missing_facts": [],
                                    "notes": ""} for system in ("A", "B")}}})
        key[case["case_id"]] = dict(zip(("A", "B"), names, strict=True))
    args.output_dir.mkdir(parents=True)
    packet = {"status": "pending_human_review", "human_verified": False,
              "dataset_sha256": digest, "report_sha256": hashlib.sha256(args.report.read_bytes()).hexdigest(),
              "scope": "Source-evidence sufficiency, not generated answer accuracy; names A/B hide pipeline labels only.",
              "instructions": ["Check required facts against the actual question first.",
                  "Read both evidence systems; record missing facts and exact source offsets for equivalent support.",
                  "Do not treat verbatim reference span absence as proof that a fact has no equivalent support.",
                  "For unanswerable questions, inspect whether the source actually provides the requested fact.",
                  "Keep original benchmark gold unchanged; proposed criterion corrections require a separate reviewed version.",
                  "Use the mapping file only after independent assessments are recorded."], "cases": rows}
    (args.output_dir / "review.json").write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n")
    (args.output_dir / "mapping-after-review.json").write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"status": packet["status"], "case_count": len(rows), "output": str(args.output_dir)}))


if __name__ == "__main__":
    main()
