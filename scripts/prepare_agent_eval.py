"""Hydrate source-checked evaluation annotations without redistributing transcripts.

The tracked manifest stores authored questions, source hashes and character
offsets. This program reads only the explicitly public prepared local corpus;
it makes no network/model calls and never promotes annotations to human gold.
"""

import argparse
import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from meeting_agent.evaluation_dataset import (
    review_content_sha256,
    source_review_records_sha256,
    validate_review_binding,
)

PROVENANCE = "agent-authored/source-checked"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "data/eval/agent-quality-v1.manifest.json"
DEFAULT_PREPARED = ROOT / "data/local/meeting-corpus/prepared"
DEFAULT_OUTPUT = ROOT / "data/local/meeting-corpus/evaluation/agent-quality-v1.json"


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def source_group(meeting_id: str) -> str:
    """AMI a/b/c/d sessions share a group; VCSum records are individual groups."""
    if re.fullmatch(r"ami-[A-Z]{2}\d{4}[a-d]", meeting_id):
        return "ami:" + meeting_id[4:-1]
    if re.fullmatch(r"vcsum-\d+", meeting_id):
        return "vcsum:" + meeting_id[6:]
    raise ValueError(f"Unsupported public source ID: {meeting_id}")


def prior_groups(dataset: dict) -> set[str]:
    """Use IDs, not potentially missing group fields, to detect series leakage."""
    return {source_group(m["meeting_id"]) for m in dataset.get("meetings", [])
            if m.get("meeting_id", "").startswith(("ami-", "vcsum-"))}


def _public_file(prepared: Path, relative: str) -> Path:
    target = (prepared / relative).resolve()
    if not target.is_relative_to(prepared.resolve()):
        raise ValueError("Source path escapes prepared corpus")
    return target


def _unreviewed(value: dict) -> None:
    if value.get("human_verified") is not False or value.get("annotation_provenance") != PROVENANCE:
        raise ValueError("This builder requires explicitly unreviewed agent-authored annotations")


def validate_dataset(dataset: dict, *, excluded_groups: set[str] | None = None) -> dict:
    """Fail closed on mutated sources, ambiguous spans and meeting/group leakage."""
    _unreviewed(dataset)
    if dataset.get("independent_test") is not False:
        raise ValueError("Agent-authored material is not an independent hidden test")
    excluded = set(excluded_groups or ()) | set(dataset.get("excluded_prior_groups", []))
    for prior in dataset.get("prior_evaluations", []):
        excluded.update(source_group(mid) for mid in prior.get("meeting_ids", []))
    meetings: dict[str, dict] = {}
    group_splits: dict[str, str] = {}
    for meeting in dataset["meetings"]:
        mid = meeting["meeting_id"]
        if mid in meetings:
            raise ValueError(f"Duplicate meeting ID: {mid}")
        if meeting.get("visibility") != "public":
            raise ValueError(f"Only explicitly public corpus records are allowed: {mid}")
        group, split = meeting["group_id"], meeting["split"]
        if group != source_group(mid):
            raise ValueError(f"Source group does not match meeting ID: {mid}")
        if group in excluded:
            raise ValueError(f"Previously evaluated series/meeting reused: {group}")
        if split not in {"dev", "test"} or group_splits.setdefault(group, split) != split:
            raise ValueError(f"Group crosses evaluation splits: {group}")
        if sha256(meeting["transcript"]) != meeting["source"]["transcript_sha256"]:
            raise ValueError(f"Transcript hash mismatch: {mid}")
        meetings[mid] = meeting
    ids: set[str] = set()
    for case in dataset["cases"]:
        cid = case["case_id"]
        if cid in ids:
            raise ValueError(f"Duplicate case ID: {cid}")
        ids.add(cid)
        _unreviewed(case)
        if case.get("independent_test") is not False:
            raise ValueError(f"Case must not claim independent hidden-test provenance: {cid}")
        meeting = meetings.get(case["meeting_id"])
        if meeting is None:
            raise ValueError(f"Case references a missing meeting: {cid}")
        if case.get("split") != meeting["split"]:
            raise ValueError(f"Case split differs from its meeting: {cid}")
        if case.get("mode") not in {"qa", "actions"}:
            raise ValueError(f"Unsupported case mode: {cid}")
        expected = case["expected"]
        if expected.get("type") not in {"answer", "abstain", "clarify", "actions"}:
            raise ValueError(f"Unsupported expected outcome: {cid}")
        if not expected.get("required_facts") or not expected.get("gold_quotes"):
            raise ValueError(f"Case needs a review rubric and exact source evidence: {cid}")
        if any(not isinstance(fact, str) or not fact.strip() for fact in expected["required_facts"]):
            raise ValueError(f"Invalid required fact: {cid}")
        quotes, spans = expected["gold_quotes"], expected["gold_spans"]
        if len(quotes) != len(spans):
            raise ValueError(f"Quote/span count mismatch: {cid}")
        transcript = meeting["transcript"]
        for quote, span in zip(quotes, spans, strict=True):
            start, end = span["char_start"], span["char_end"]
            if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(transcript):
                raise ValueError(f"Invalid character span: {cid}")
            if not quote or transcript[start:end] != quote or sha256(quote) != span["quote_sha256"]:
                raise ValueError(f"Quote does not match frozen source span: {cid}")
            if transcript.find(quote) != start or transcript.find(quote, start + 1) != -1:
                raise ValueError(f"Ambiguous repeated quote: {cid}")
        if expected["type"] == "actions":
            if case["mode"] != "actions" or not expected.get("expected_actions"):
                raise ValueError(f"Expected actions require action mode and annotated actions: {cid}")
            for action in expected["expected_actions"]:
                if not action.get("title_hint") or not action.get("owner") or "due_date" not in action:
                    raise ValueError(f"Action lacks explicit title/owner/date annotation: {cid}")
    if not meetings or not ids:
        raise ValueError("Evaluation requires meetings and cases")
    return {"meetings": len(meetings), "groups": len(group_splits), "cases": len(ids),
            "by_split": dict(Counter(c["split"] for c in dataset["cases"])),
            "by_expected_type": dict(Counter(c["expected"]["type"] for c in dataset["cases"])),
            "gold_quotes": sum(len(c["expected"]["gold_quotes"]) for c in dataset["cases"]),
            "human_verified_cases": 0, "independent_test": False}


def hydrate_manifest(manifest: dict, prepared: Path, *, excluded_groups: set[str] | None = None) -> dict:
    _unreviewed(manifest)
    records = {}
    for line in (prepared / "records.jsonl").read_text().splitlines():
        record = json.loads(line)
        if record["record_id"] in records:
            raise ValueError("Duplicate record in prepared corpus")
        records[record["record_id"]] = record
    dataset = deepcopy(manifest)
    dataset["kind"] = "source_checked_agent_authored_development_dataset"
    dataset["manifest_sha256"] = sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    dataset["meetings"] = []
    for spec in manifest["meetings"]:
        mid = spec["meeting_id"]
        record = records[mid]
        if record.get("visibility") != "public":
            raise ValueError(f"Prepared source is not public: {mid}")
        if record["group_id"] != spec["group_id"]:
            raise ValueError(f"Prepared group mismatch: {mid}")
        raw = json.loads(_public_file(prepared, record["meeting_file"]).read_text())
        expected_hash = spec["transcript_sha256"]
        if sha256(raw["transcript"]) != expected_hash or record["transcript_sha256"] != expected_hash:
            raise ValueError(f"Source changed since annotation: {mid}")
        dataset["meetings"].append({
            "meeting_id": mid, "title": raw["title"], "meeting_date": raw.get("meeting_date"),
            "transcript": raw["transcript"], "visibility": "public", "group_id": spec["group_id"],
            "split": spec["split"], "language": record.get("language"),
            "source": {"corpus": record["source_corpus"], "source_id": record["source_id"],
                       "source_transcript": record["source_transcript"],
                       "transcript_sha256": expected_hash, "prepared_split": record["split"],
                       "prepared_split_origin": record.get("split_origin"),
                       "official_source_split": record.get("source_split"),
                       "date_origin": record.get("date_origin")},
        })
    meetings = {m["meeting_id"]: m for m in dataset["meetings"]}
    for case in dataset["cases"]:
        transcript = meetings[case["meeting_id"]]["transcript"]
        case["expected"]["gold_quotes"] = [
            transcript[span["char_start"]:span["char_end"]]
            for span in case["expected"]["gold_spans"]]
    dataset["validation"] = validate_dataset(dataset, excluded_groups=excluded_groups)
    return dataset


def annotation_review_template(dataset: dict) -> dict:
    return {"dataset_id": dataset["dataset_id"], "manifest_sha256": dataset["manifest_sha256"],
            "dataset_sha256": sha256(json.dumps(dataset, ensure_ascii=False, sort_keys=True)),
            "source_sha256": {m["meeting_id"]: m["source"]["transcript_sha256"]
                              for m in dataset["meetings"]},
            "purpose": "Source annotation review; this does not grade model answers.",
            "reviewer_type": None,
            "human_verified": False, "cases": [
                {"case_id": c["case_id"], "source_review": {
                    "decision": None, "reviewer": None, "reviewed_at": None, "notes": None,
                    "question_is_unambiguous_or_intentionally_clarify": None,
                    "required_facts_supported": None, "quotes_sufficient_in_context": None,
                    "negative_claim_checked_against_full_transcript": None,
                    "action_owner_and_deadline_supported": None,
                }} for c in dataset["cases"]]}


def import_source_reviews(dataset: dict, reviews: dict) -> dict:
    """Validate a human's signed-off annotation file; never author their verdicts.

    reviewer_type is a human attestation, not an authentication mechanism. Hash
    binding and complete coverage prevent accidental application to other data.
    """
    validate_dataset(dataset)
    template = annotation_review_template(dataset)
    for key in ("dataset_id", "manifest_sha256", "dataset_sha256", "source_sha256"):
        if reviews.get(key) != template[key]:
            raise ValueError(f"Source review binding mismatch: {key}")
    if reviews.get("reviewer_type") != "human":
        raise ValueError("Source approval requires an explicit human reviewer attestation")
    rows = reviews.get("cases", [])
    expected_ids = {c["case_id"] for c in dataset["cases"]}
    if (len(rows) != len(expected_ids)
            or {c.get("case_id") for c in rows} != expected_ids):
        raise ValueError("Source review must cover every case exactly once")
    cases = {c["case_id"]: c for c in dataset["cases"]}
    approved = set()
    for row in rows:
        review = row.get("source_review", {})
        decision = review.get("decision")
        if decision not in {"approved", "changes_requested"}:
            raise ValueError("Source review decision must be approved or changes_requested")
        for key in ("reviewer", "reviewed_at", "notes"):
            if not isinstance(review.get(key), str) or not review[key].strip():
                raise ValueError(f"Source review requires a nonempty {key}")
        try:
            when = datetime.fromisoformat(review["reviewed_at"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Source review timestamp must be ISO 8601") from exc
        if when.tzinfo is None:
            raise ValueError("Source review timestamp requires a timezone")
        if decision == "approved":
            checks = ["question_is_unambiguous_or_intentionally_clarify",
                      "required_facts_supported", "quotes_sufficient_in_context"]
            case = cases[row["case_id"]]
            if case["expected"]["type"] == "abstain":
                checks.append("negative_claim_checked_against_full_transcript")
            if case["mode"] == "actions":
                checks.append("action_owner_and_deadline_supported")
            if any(review.get(check) is not True for check in checks):
                raise ValueError("Approved source annotations require all applicable checks")
            approved.add(row["case_id"])
    result = deepcopy(dataset)
    all_approved = len(approved) == len(cases)
    result["human_verified"] = all_approved
    result["annotation_status"] = "human_source_review_approved" if all_approved else "changes_requested"
    result["human_review_metadata"] = {
        "reviewer_type": "human", "identity_assurance": "reviewer_attestation_not_authentication",
        "source_reviews_sha256": sha256(json.dumps(reviews, ensure_ascii=False, sort_keys=True)),
        "reviewed_dataset_sha256": template["dataset_sha256"],
        "approved_content_sha256": review_content_sha256(dataset),
        "approved_cases": len(approved), "total_cases": len(cases),
    }
    by_id = {row["case_id"]: row["source_review"] for row in rows}
    for case in result["cases"]:
        case["source_review"] = deepcopy(by_id[case["case_id"]])
        case["human_verified"] = case["case_id"] in approved
        case["annotation_status"] = (
            "human_source_review_approved" if case["human_verified"] else "changes_requested")
    result["validation"]["human_verified_cases"] = len(approved)
    result["human_review_metadata"]["approved_reviews_sha256"] = source_review_records_sha256(result)
    # Original agent authorship and independent_test=false deliberately survive approval.
    validate_review_binding(result)
    return result


def render_annotation_review(dataset: dict) -> str:
    status = ("**原文标注已由人工签署审核；原始作者仍为代理，不是独立隐藏测试。**"
              if dataset["human_verified"] else
              "**存在待人工审核或需修改条目；agent-authored/source-checked，不是独立隐藏测试。**")
    lines = [f"# {dataset['dataset_id']} 原文标注审核包", "",
             status, "",
             "先审问题和原文，再审事实；不要根据模型答案改金标。引用 offsets 为 Python 字符半开区间。", "",
             f"Manifest SHA256: `{dataset['manifest_sha256']}`", ""]
    meetings = {m["meeting_id"]: m for m in dataset["meetings"]}
    for case in dataset["cases"]:
        meeting, expected = meetings[case["meeting_id"]], case["expected"]
        lines.extend([f"## {case['case_id']}", "",
                      f"会议 `{case['meeting_id']}` / group `{meeting['group_id']}` / {case['split']} / "
                      f"{case['mode']} → {expected['type']}", "", case["question"], "", "必需事实：", ""])
        lines.extend(f"- [ ] {fact}" for fact in expected["required_facts"])
        if expected.get("expected_actions"):
            lines.extend(["", "待办标注：", "", "```json",
                          json.dumps(expected["expected_actions"], ensure_ascii=False, indent=2), "```"])
        if expected.get("forbidden_assertions"):
            lines.extend(["", "禁止断言：", ""])
            lines.extend(f"- {fact}" for fact in expected["forbidden_assertions"])
        lines.extend(["", "证据（必须结合完整会议核验；负例的片段本身不能证明全篇缺失）：", ""])
        for quote, span in zip(expected["gold_quotes"], expected["gold_spans"], strict=True):
            line_number = meeting["transcript"].count("\n", 0, span["char_start"]) + 1
            lines.extend([f"字符 [{span['char_start']}, {span['char_end']})，原文行 {line_number}：", ""])
            lines.extend(f"> {line}" for line in quote.splitlines())
            lines.append("")
        decision = case.get("source_review", {}).get("decision", "待填写")
        lines.extend([f"人工结论：{decision}（approved / changes_requested）；审核人、时间及理由见 annotation-review.json。", ""])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--prepared", type=Path, default=DEFAULT_PREPARED)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--prior-dataset", type=Path, action="append", default=[])
    parser.add_argument("--source-reviews", type=Path, help="Import human source-annotation decisions bound to this exact dataset")
    parser.add_argument("--force", action="store_true", help="Replace generated files, including an existing review template")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    excluded: set[str] = set()
    for path in args.prior_dataset:
        excluded.update(prior_groups(json.loads(path.read_text())))
    dataset = hydrate_manifest(manifest, args.prepared, excluded_groups=excluded)
    reviews = annotation_review_template(dataset)
    if args.source_reviews:
        reviews = json.loads(args.source_reviews.read_text())
        dataset = import_source_reviews(dataset, reviews)
    review_path = args.output.with_name(args.output.stem + "-review.md")
    template_path = args.output.with_name(args.output.stem + ".annotation-review.json")
    paths = (args.output, review_path, template_path)
    if not args.force and any(path.exists() for path in paths):
        raise SystemExit("Generated output exists; choose a new --output or explicitly use --force.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dataset, ensure_ascii=False, indent=2) + "\n")
    review_path.write_text(render_annotation_review(dataset))
    template_path.write_text(json.dumps(reviews, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"output": str(args.output), "annotation_review": str(review_path),
                      **dataset["validation"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
