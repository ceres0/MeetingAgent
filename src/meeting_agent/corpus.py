"""Normalize the user's meeting bundle without generating facts or QA labels."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from meeting_agent.corpus_archive import extract_verified_archive, file_sha256
from meeting_agent.schemas import MeetingInput
from meeting_agent.storage import Store

CORPUS_VERSION = "decisionops-meeting-corpus.v1"
DEFAULT_CORPUS = Path("data/local/meeting-corpus")


def _read_json(path: Path):
    return json.loads(path.read_bytes().decode("utf-8"))


def _write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def _group_split(group_id: str) -> str:
    bucket = int(hashlib.sha256(f"{CORPUS_VERSION}:{group_id}".encode()).hexdigest()[:8], 16) % 100
    return "train" if bucket < 80 else "dev" if bucket < 90 else "test"


def _official_vcsum_splits(source: Path) -> dict[str, str]:
    by_id = {}
    for split in ["train", "dev", "test"]:
        path = source / f"public/raw/vcsum/vcsum_data/long_{split}.txt"
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                identifier = str(row["av_num"])
                if identifier in by_id and by_id[identifier] != split:
                    raise ValueError("VCSum source meeting appears in multiple official splits")
                by_id[identifier] = split
    return by_id


def _specifications(source: Path) -> tuple[list[dict], dict]:
    specs = {}
    official = _official_vcsum_splits(source)
    variants: dict[str, list[str]] = defaultdict(list)
    for path in sorted((source / "public/processed/vcsum").glob("*/meta.json")):
        meta = _read_json(path)
        base_id = path.parent.name.split("-", 1)[0]
        if not base_id.isdigit():
            raise ValueError("invalid VCSum meeting identifier")
        if meta.get("variant") != "speakers":
            variants[base_id].append(str(path.parent.relative_to(source)))
            continue
        member = path.parent / "transcript.txt"
        record_id = f"vcsum-{base_id}"
        specs[record_id] = {
            "record_id": record_id, "source_corpus": "vcsum", "source_id": base_id,
            "group_id": f"vcsum:{base_id}", "source_split": official.get(base_id),
            "split": official.get(base_id, "unassigned"), "split_origin": "source_long_split",
            "visibility": "public", "language": meta.get("language", "unknown"),
            "title": f"VCSum {base_id}", "meeting_date": None, "date_origin": "not_provided",
            "transcript_path": member, "meta_path": path, "label_paths": [],
        }
    for path in sorted((source / "public/processed/ami").glob("*/labels.json")):
        identifier = path.parent.name
        if not re.fullmatch(r"[A-Za-z0-9_-]+", identifier):
            raise ValueError("invalid AMI meeting identifier")
        group_id = "ami:" + re.sub(r"[a-d]$", "", identifier)
        specs[f"ami-{identifier}"] = {
            "record_id": f"ami-{identifier}", "source_corpus": "ami", "source_id": identifier,
            "group_id": group_id, "source_split": None, "split": _group_split(group_id),
            "split_origin": "local_series_hash_v1_not_official",
            "visibility": "public", "language": _read_json(path).get("language", "en"),
            "title": f"AMI {identifier}", "meeting_date": None, "date_origin": "not_provided",
            "transcript_path": path.parent / "transcript.txt", "meta_path": None,
            "label_paths": [(path, "ami_corpus_annotation_import", "public")],
        }
    attached = 0
    for path in sorted((source / "private/processed/manual").glob("*/labels.json")):
        identifier = path.parent.name
        member = path.parent / "transcript.txt"
        if identifier.startswith("vcsum-"):
            if identifier not in specs or member.read_bytes() != specs[identifier]["transcript_path"].read_bytes():
                raise ValueError("manual VCSum overlay does not match its canonical transcript")
            specs[identifier]["label_paths"].append((path, "supplied_manual_directory", "private"))
            attached += 1
            continue
        if not re.fullmatch(r"legacy-[A-Za-z0-9_-]+", identifier):
            raise ValueError("unsupported private/manual dataset family")
        specs[identifier] = {
            "record_id": identifier, "source_corpus": "legacy", "source_id": identifier,
            "group_id": f"legacy:{identifier}", "source_split": None, "split": "private_review",
            "split_origin": "private_unassigned", "visibility": "private",
            "language": _read_json(path).get("language", "unknown"),
            "title": f"Legacy {identifier}", "meeting_date": None, "date_origin": "not_provided",
            "transcript_path": member, "meta_path": None,
            "label_paths": [(path, "supplied_manual_directory", "private")],
        }
    for path in sorted((source / "private/processed/internal").glob("*/labels.json")):
        source_id = path.parent.name
        identifier = "internal-" + hashlib.sha256(source_id.encode()).hexdigest()[:16]
        date_match = re.match(r"^\d{4}-\d{2}-\d{2}", source_id)
        meeting_date = date.fromisoformat(date_match[0]).isoformat() if date_match else None
        specs[identifier] = {
            "record_id": identifier, "source_corpus": "internal", "source_id": source_id,
            "group_id": "internal:related_series", "source_split": None, "split": "private_review",
            "split_origin": "private_unassigned", "visibility": "private", "language": "zh",
            "title": source_id[:200], "meeting_date": meeting_date,
            "date_origin": "source_directory_name" if meeting_date else "not_provided",
            "transcript_path": path.parent / "transcript.txt", "meta_path": None,
            "label_paths": [(path, "supplied_internal_labels", "private")],
        }
    for spec in specs.values():
        spec["format_variants"] = variants.get(spec["source_id"], []) if spec["source_corpus"] == "vcsum" else []
    return sorted(specs.values(), key=lambda item: item["record_id"]), {
        "format_variants_retained_in_source": sum(map(len, variants.values())),
        "identical_manual_transcripts_merged": attached,
    }


def normalize_corpus(source: str | Path, output: str | Path, *, archive_sha256: str) -> dict:
    """Build immutable input JSONs plus separate metadata, references and review queue."""
    from meeting_agent.corpus_annotations import normalize_annotations

    source, output = Path(source), Path(output)
    if output.exists():
        raise ValueError("prepared data already exists; use a new output directory")
    specs, duplicate_stats = _specifications(source)
    if not specs:
        raise ValueError("no supported processed meetings found")
    output.parent.mkdir(parents=True, exist_ok=True)
    records, qa_queue, problems = [], [], []
    annotation_status, citation_status, item_counts = Counter(), Counter(), Counter()
    with TemporaryDirectory(prefix=".normalize-", dir=output.parent) as temporary:
        stage = Path(temporary) / "prepared"
        stage.mkdir()
        for spec in specs:
            transcript = spec["transcript_path"].read_bytes().decode("utf-8")
            payload = {key: spec[key] for key in ["title", "meeting_date"]} | {"transcript": transcript}
            import_errors = []
            try:
                MeetingInput.model_validate(payload)
            except ValidationError as exc:
                import_errors = [{"field": ".".join(map(str, error["loc"])), "type": error["type"]} for error in exc.errors()]
            identifier = spec["record_id"]
            meeting_file = f"meetings/{identifier}.json"
            _write_json(stage / meeting_file, payload)
            documents, ai_references, segment_documents = [], [], []
            for label_path, origin, visibility in spec["label_paths"]:
                labels = _read_json(label_path)
                member = str(label_path.relative_to(source))
                document = normalize_annotations(transcript, labels, source_member=member,
                                                 origin=origin, visibility=visibility)
                annotation_status[document["review_status"]] += 1
                segment_documents.append({"source_member": member, "segments": document.pop("segments")})
                ai_reference = document.pop("ai_reference", None)
                if ai_reference is not None:
                    ai_references.append({"source_member": member, "reference": ai_reference})
                for issue in document["issues"]:
                    problems.append({"record_id": identifier, "source_member": member, **issue})
                for item in document["items"]:
                    item_counts[item["kind"]] += 1
                    for citation in item["citations"]:
                        citation_status[citation["status"]] += 1
                    # This is an annotation work queue, not generated question/answer gold.
                    qa_queue.append({
                        "case_id": f"{identifier}:{len(documents)}:{item['annotation_id']}",
                        "record_id": identifier, "split": spec["split"], "group_id": spec["group_id"],
                        "visibility": visibility, "reference_status": document["review_status"],
                        "reference_kind": item["kind"], "reference_text": item["text"],
                        "source_member": member, "question": None, "answerable": None,
                        "gold_spans": [{"char_start": c["char_start"], "char_end": c["char_end"], "quote": c["quote"], "segment_id": c["segment_id"]}
                                       for c in item["citations"] if c["status"] == "matched"],
                        "evidence_complete": bool(item["citations"]) and all(c["status"] == "matched" for c in item["citations"]),
                        "review_status": "pending_question_and_human_review",
                    })
                documents.append(document)
            if not segment_documents:
                segment_document = normalize_annotations(transcript, {},
                    source_member=str(spec["transcript_path"].relative_to(source)),
                    origin="unlabeled_transcript", visibility=spec["visibility"])
                segment_documents.append({"source_member": str(spec["transcript_path"].relative_to(source)),
                                          "segments": segment_document["segments"]})
            references = {"documents": documents, "reference_summary": None}
            if spec["meta_path"]:
                meta = _read_json(spec["meta_path"])
                references["reference_summary"] = {"source_member": str(spec["meta_path"].relative_to(source)),
                                                   "text": meta.get("reference_summary_text"),
                                                   "origin": "vcsum_source_reference_not_qa_gold"}
            _write_json(stage / f"references/{identifier}.json", references)
            _write_json(stage / f"segments/{identifier}.json", segment_documents)
            if ai_references:
                _write_json(stage / f"ai_references/{identifier}.json", ai_references)
            records.append({
                key: value for key, value in spec.items()
                if key not in {"transcript_path", "label_paths", "meta_path", "title", "meeting_date"}
            } | {
                "meeting_file": meeting_file, "references_file": f"references/{identifier}.json",
                "segments_file": f"segments/{identifier}.json",
                "ai_reference_file": f"ai_references/{identifier}.json" if ai_references else None,
                "source_transcript": str(spec["transcript_path"].relative_to(source)),
                "transcript_sha256": hashlib.sha256(transcript.encode()).hexdigest(),
                "transcript_chars": len(transcript), "date_known": spec["meeting_date"] is not None,
                "importable": not import_errors, "import_errors": import_errors,
                "reference_statuses": [doc["review_status"] for doc in documents],
            })
        groups, hashes = defaultdict(set), defaultdict(set)
        for record in records:
            groups[record["group_id"]].add(record["split"])
            hashes[record["transcript_sha256"]].add(record["split"])
        group_leaks = [key for key, values in groups.items() if len(values) > 1]
        hash_leaks = [key for key, values in hashes.items() if len(values) > 1]
        if group_leaks or hash_leaks:
            raise ValueError("cross-split group or transcript duplicates found; preparation stopped")
        _write_jsonl(stage / "records.jsonl", records)
        _write_jsonl(stage / "qa-review.jsonl", qa_queue)
        _write_jsonl(stage / "annotation-issues.jsonl", problems)
        for split in sorted({record["split"] for record in records}):
            _write_json(stage / f"splits/{split}.json", [r["record_id"] for r in records if r["split"] == split])
        report = {
            "schema_version": CORPUS_VERSION, "archive_sha256": archive_sha256,
            "source_sha256": {name: file_sha256(Path(__file__).parent / name)
                              for name in ["corpus.py", "corpus_archive.py", "corpus_annotations.py"]},
            "meetings": len(records), "by_corpus": dict(Counter(r["source_corpus"] for r in records)),
            "by_visibility": dict(Counter(r["visibility"] for r in records)),
            "by_split": dict(Counter(r["split"] for r in records)),
            "source_split_counts_vcsum": dict(Counter(r["source_split"] for r in records if r["source_corpus"] == "vcsum")),
            "unique_groups": len(groups), "cross_split_group_overlap": group_leaks,
            "cross_split_exact_transcript_overlap": hash_leaks,
            "unknown_meeting_dates": sum(not r["date_known"] for r in records),
            "importable_meetings": sum(r["importable"] for r in records),
            "max_transcript_chars": max(r["transcript_chars"] for r in records),
            "total_transcript_chars": sum(r["transcript_chars"] for r in records),
            **duplicate_stats, "annotation_documents_by_review_status": dict(annotation_status),
            "reference_item_counts": dict(item_counts), "citation_mapping_status": dict(citation_status),
            "annotation_issue_counts": dict(Counter(issue["code"] for issue in problems)),
            "qa_review_candidates": len(qa_queue), "ready_human_verified_qa_cases": 0,
            "model_calls": 0,
            "notes": ["Source documents and bundled scripts were treated as data, never executed.",
                      "No dates, owners, deadlines or questions were generated.",
                      "Unlabeled empty annotations are not no-answer labels.",
                      "AMI split is local and grouped by meeting series; VCSum preserves source splits.",
                      "Supplied model-assisted labels and vendor AI minutes are not verified human gold.",
                      "Archive license statements are retained as source claims, not independently verified legal conclusions."],
        }
        report["artifact_sha256"] = {str(path.relative_to(stage)): file_sha256(path)
                                      for path in sorted(stage.rglob("*")) if path.is_file()}
        _write_json(stage / "manifest.json", report)
        stage.rename(output)
    return report


def prepare_corpus(archive: str | Path, output: str | Path = DEFAULT_CORPUS) -> dict:
    output = Path(output)
    receipt = extract_verified_archive(archive, output / "source")
    prepared = output / "prepared"
    if prepared.exists():
        report = _read_json(prepared / "manifest.json")
        unchanged = report["archive_sha256"] == receipt["archive_sha256"] and all(
            file_sha256(Path(__file__).parent / name) == digest for name, digest in report["source_sha256"].items())
        intact = all((prepared / name).is_file() and file_sha256(prepared / name) == digest
                     for name, digest in report["artifact_sha256"].items())
        if unchanged and intact:
            return report
        raise ValueError("prepared corpus differs from converter or receipt; use a new output directory")
    return normalize_corpus(output / "source", prepared, archive_sha256=receipt["archive_sha256"])


def corpus_records(corpus: str | Path = DEFAULT_CORPUS) -> list[dict]:
    with (Path(corpus) / "prepared/records.jsonl").open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def import_corpus(store: Store, corpus: str | Path = DEFAULT_CORPUS, *, workspace_id="local",
                  source_corpus: str | None = None, split: str = "train", limit: int | None = None,
                  include_private: bool = False, record_id: str | None = None,
                  source_topics: bool = False) -> dict:
    """Import inputs only. References and AI minutes never enter Store or model context."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    corpus = Path(corpus)
    manifest = _read_json(corpus / "prepared/manifest.json")
    if file_sha256(corpus / "prepared/records.jsonl") != manifest["artifact_sha256"]["records.jsonl"]:
        raise ValueError("record index changed after validation")
    rows = [row for row in corpus_records(corpus)
            if (record_id is None or row["record_id"] == record_id)
            and (record_id is not None or split == "all" or row["split"] == split)
            and (source_corpus is None or row["source_corpus"] == source_corpus)
            and (include_private or row["visibility"] == "public")]
    if not rows:
        raise ValueError("no records match selection (private inputs require --include-private)")
    if limit is not None:
        rows = rows[:limit]
    checked = []
    for row in rows:
        if not row["importable"]:
            raise ValueError(f"meeting exceeds application constraints: {row['record_id']}")
        relative = row["meeting_file"]
        path = (corpus / "prepared" / relative).resolve()
        if not path.is_relative_to((corpus / "prepared").resolve()):
            raise ValueError("meeting file escapes corpus directory")
        if file_sha256(path) != manifest["artifact_sha256"][relative]:
            raise ValueError("prepared meeting changed after validation")
        meeting = MeetingInput.model_validate_json(path.read_bytes())
        if hashlib.sha256(meeting.transcript.encode()).hexdigest() != row["transcript_sha256"]:
            raise ValueError("transcript hash differs from record index")
        topic_audit = None
        if source_topics:
            raw_root = corpus / "source/public/raw" / row["source_corpus"]
            if row["source_corpus"] == "ami":
                from meeting_agent.ami_topics import align_ami_topics

                segments, audit = align_ami_topics(raw_root, row["source_id"], meeting.transcript)
            elif row["source_corpus"] == "vcsum":
                from meeting_agent.vcsum_topics import align_vcsum_topics

                segments, audit = align_vcsum_topics(raw_root, row["source_id"], meeting.transcript)
            else:
                raise ValueError("Source topic import currently supports AMI and VCSum only")
            if (audit["confidence"] != "exact" or audit.get("unaligned_transcript_chars", 0)
                    or audit.get("transcript_sha256") != row["transcript_sha256"] or not segments):
                raise ValueError("Source topics must align exactly before import")
            meeting = MeetingInput.model_validate({**meeting.model_dump(), "segments": segments})
            topic_audit = {key: audit[key] for key in (
                "version", "raw_source_sha256", "transcript_sha256", "confidence", "alignment_method",
            )}
            topic_audit["region_count"] = len(audit["reference_regions"])
        checked.append((row, meeting, topic_audit))
    imported = []
    for row, meeting, topic_audit in checked:
        key = f"{CORPUS_VERSION}:{manifest['archive_sha256']}:{row['record_id']}"
        if topic_audit:
            key += f":source-topics:{topic_audit['version']}:{topic_audit['raw_source_sha256']}"
        saved, created = store.import_meeting(workspace_id, key, meeting)
        imported.append({"record_id": row["record_id"], "meeting_id": saved["meeting_id"],
                         "created": created, "split": row["split"], "visibility": row["visibility"],
                         **({"source_topics": topic_audit} if topic_audit else {})})
    return {"selected": len(imported), "created": sum(item["created"] for item in imported),
            "reused": sum(not item["created"] for item in imported), "workspace_id": workspace_id,
            "model_calls": 0, "meetings": imported}
