"""Apply an evaluator-only calibration overlay to unchanged local source cases.

No model or network calls are made. The original data and grades are read-only;
the output remains an agent-proposed diagnostic regression, pending human review.
"""

import argparse
import hashlib
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "data/local/meeting-corpus/evaluation"
DEFAULT_CALIBRATION = ROOT / "data/eval/agent-quality-v2.calibration.json"


def sha256(value: bytes | str) -> str:
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def _unreviewed(value: dict) -> None:
    if value.get("human_verified") is not False:
        raise ValueError("Calibration must not claim human verification")
    if value.get("agent_proposed_calibration") is not True:
        raise ValueError("Calibration must retain agent-proposed provenance")


def _span(transcript: str, span: dict) -> str:
    start, end = span["char_start"], span["char_end"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(transcript):
        raise ValueError("Invalid source span")
    quote = transcript[start:end]
    if sha256(quote) != span["quote_sha256"]:
        raise ValueError("Source span hash mismatch")
    if transcript.count(quote) != 1:
        raise ValueError("Source evidence must have an unambiguous location")
    return quote


def verify_local_sources(base: dict, calibration: dict, root: Path = ROOT) -> None:
    """Check that agent audits and actual local source files still match their bindings."""
    source_root = (root / "data/local/meeting-corpus/source").resolve()
    for audit in calibration["source_audits"]:
        path = root / audit["path"]
        if sha256(path.read_bytes()) != audit["sha256"]:
            raise ValueError("Source audit artifact hash changed")
    for meeting in base["meetings"]:
        path = (source_root / meeting["source"]["source_transcript"]).resolve()
        if not path.is_relative_to(source_root):
            raise ValueError("Source file escapes the local corpus")
        if path.read_text(encoding="utf-8") != meeting["transcript"]:
            raise ValueError("Local source file differs from embedded transcript")


def build_calibrated_dataset(base_raw: bytes, calibration_raw: bytes) -> dict:
    """Bind rubric changes to exact original question, transcript and source bytes."""
    base, calibration = json.loads(base_raw), json.loads(calibration_raw)
    _unreviewed(calibration)
    if calibration.get("independent_test") is not False:
        raise ValueError("This is diagnostic regression, not an independent test")
    if sha256(base_raw) != calibration["source_dataset"]["sha256"]:
        raise ValueError("Original dataset hash changed")
    by_id = {case["case_id"]: case for case in base["cases"]}
    meetings = {meeting["meeting_id"]: meeting for meeting in base["meetings"]}
    rows = {row["case_id"]: row for row in calibration["cases"]}
    if len(by_id) != len(base["cases"]) or len(rows) != len(calibration["cases"]):
        raise ValueError("Duplicate case ID")
    if set(rows) != set(by_id):
        raise ValueError("Calibration must cover exactly the original cases")
    for case_id, row in rows.items():
        _unreviewed(row)
        case = by_id[case_id]
        if row["meeting_id"] != case["meeting_id"]:
            raise ValueError("Calibration changed the meeting binding")
        transcript = meetings[case["meeting_id"]]["transcript"]
        if sha256(case["question"]) != row["original_question_sha256"]:
            raise ValueError("Original question hash mismatch")
        if (sha256(transcript) != row["source_transcript_sha256"]
                or sha256(transcript) != meetings[case["meeting_id"]]["source"]["transcript_sha256"]):
            raise ValueError("Source transcript hash mismatch")
        if row["original_v1_required_facts"] != case["expected"]["required_facts"]:
            raise ValueError("Original rubric history changed")
        if row["expected_response_kind"] != case["expected"]["type"]:
            raise ValueError("Response-kind changes require a separate question version")
        facts = row["minimum_required_facts"]
        if not facts or any(not isinstance(fact, str) or not fact.strip() for fact in facts):
            raise ValueError("Minimum required facts must be nonempty strings")
        for quote, span in zip(case["expected"]["gold_quotes"],
                               case["expected"]["gold_spans"], strict=True):
            if _span(transcript, span) != quote:
                raise ValueError("Original quote changed")
        for span in row["evidence_span_supplement_suggestions"]:
            _span(transcript, span)
        indexes = row["original_reference_span_indexes_for_minimum"]
        if (len(indexes) != len(set(indexes))
                or any(type(index) is not int or not 0 <= index < len(case["expected"]["gold_spans"])
                       for index in indexes)):
            raise ValueError("Invalid original reference span index")

    selection = calibration["round1"]
    selected = selection["case_ids"]
    if len(set(selected)) != len(selected) or len(selected) != selection["case_count"]:
        raise ValueError("Invalid round selection")
    if not set(selected).issubset(by_id):
        raise ValueError("Round selection contains an unknown case")
    rewritten = {revision["original_case_id"]
                 for revision in calibration.get("question_revision_proposals", [])}
    if rewritten & set(selected):
        raise ValueError("Rewritten-question proposals cannot enter unchanged-question comparison")
    dataset = deepcopy(base)
    dataset.pop("validation", None)
    dataset["parent_manifest_sha256"] = dataset.pop("manifest_sha256", None)
    dataset.update({
        "dataset_id": selection["dataset_id"],
        "kind": "agent_proposed_diagnostic_regression",
        "human_verified": False,
        "agent_proposed_calibration": True,
        "annotation_status": "pending_human_review",
        "independent_test": False,
        "split_policy": "All selected cases are previously seen diagnostic regressions. Original dev/test labels are retained only as provenance; benchmark_split is regression.",
        "calibration": {
            "id": calibration["calibration_id"],
            "sha256": sha256(calibration_raw),
            "source_dataset_sha256": sha256(base_raw),
            "human_verified": False,
            "agent_proposed_calibration": True,
            "policy": calibration["policy"],
            "selection": selection,
        },
    })
    dataset["limitations"] += [
        "Selected after examining earlier failures; diagnostic regression only, not a blind test.",
        "Rubric changes require separate rescoring of preserved baseline outputs; rubric-only gains are not agent improvements.",
        "Optional context is not required for core success; volunteered context must still be correct and cited.",
    ]
    dataset["cases"] = []
    for case_id in selected:
        case, row = deepcopy(by_id[case_id]), rows[case_id]
        transcript = meetings[case["meeting_id"]]["transcript"]
        original_expected = deepcopy(case["expected"])
        spans = [original_expected["gold_spans"][index]
                 for index in row["original_reference_span_indexes_for_minimum"]]
        spans += [{key: span[key] for key in ("char_start", "char_end", "quote_sha256")}
                  for span in row["evidence_span_supplement_suggestions"]
                  if span.get("apply_to_round1_reference_evidence") is True]
        unique = {(span["char_start"], span["char_end"]): span for span in spans}
        spans = list(unique.values())
        if not spans:
            raise ValueError("Selected case requires reference evidence")
        case["expected"].update({
            "required_facts": deepcopy(row["minimum_required_facts"]),
            "optional_context": deepcopy(row["optional_context"]),
            "forbidden_assertions": deepcopy(row["forbidden_behavior"]),
            "response_kind": row["expected_response_kind"],
            "contract_notes": deepcopy(row["contract_notes"]),
            "gold_spans": spans,
            "gold_quotes": [_span(transcript, span) for span in spans],
        })
        case.update({
            "benchmark_split": "regression", "agent_proposed_calibration": True,
            "calibration": {"original_question_sha256": row["original_question_sha256"],
                            "original_v1_expected": original_expected,
                            "human_verified": False, "agent_proposed_calibration": True},
        })
        dataset["cases"].append(case)
    mids = {case["meeting_id"] for case in dataset["cases"]}
    dataset["meetings"] = [deepcopy(meeting) for mid, meeting in meetings.items() if mid in mids]
    for meeting in dataset["meetings"]:
        meeting["benchmark_split"] = "regression"
    dataset["validation"] = {
        "meetings": len(mids), "cases": len(selected),
        "by_expected_type": dict(Counter(case["expected"]["type"] for case in dataset["cases"])),
        "gold_quotes": sum(len(case["expected"]["gold_quotes"]) for case in dataset["cases"]),
        "original_source_and_question_hashes_verified": True,
        "original_and_supplement_span_hashes_verified": True,
        "human_verified_cases": 0, "independent_test": False,
    }
    return dataset


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=LOCAL / "agent-quality-v1.json")
    parser.add_argument("--calibration", type=Path, default=DEFAULT_CALIBRATION)
    parser.add_argument("--output", type=Path, default=LOCAL / "agent-quality-round1-12.json")
    args = parser.parse_args()
    if args.output.resolve() in {args.dataset.resolve(), args.calibration.resolve()}:
        raise ValueError("Output must not overwrite source dataset or calibration")
    base_raw, calibration_raw = args.dataset.read_bytes(), args.calibration.read_bytes()
    dataset = build_calibrated_dataset(base_raw, calibration_raw)
    verify_local_sources(json.loads(base_raw), json.loads(calibration_raw))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dataset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "local_sources_and_audits_verified": True,
                      **dataset["validation"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
