import json

import pytest

from meeting_agent.corpus import corpus_records, import_corpus, normalize_corpus
from meeting_agent.storage import Store


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value,
                    encoding="utf-8")


def make_source(tmp_path):
    root = tmp_path / "corpus/source"
    transcript = "发言人1: 周五完成设计。\n发言人2: 没有讨论预算。\n"
    write(root / "public/raw/vcsum/vcsum_data/long_train.txt", '{"av_num":"123"}\n')
    write(root / "public/processed/vcsum/123/transcript.txt", transcript)
    write(root / "public/processed/vcsum/123/meta.json", {
        "name": "123", "language": "zh", "variant": "speakers",
        "reference_summary_text": "REFERENCE_ONLY_DO_NOT_PUT_IN_MODEL_CONTEXT",
    })
    write(root / "public/processed/vcsum/123-plain/meta.json", {"name": "123-plain", "variant": "plain"})
    write(root / "private/processed/manual/vcsum-123/transcript.txt", transcript)
    write(root / "private/processed/manual/vcsum-123/labels.json", {
        "_status": "done", "_note": "由 Claude 标注，需人工复核", "segment_count": 2,
        "segment_index": [
            {"segment_id": "seg-0000", "speaker": "发言人1", "at": None, "text": "周五完成设计。"},
            {"segment_id": "seg-0001", "speaker": "发言人2", "at": None, "text": "没有讨论预算。"},
        ],
        "decisions": [{"text": "周五完成设计", "citations": [{"segment_id": "seg-0000", "quote": "周五完成设计。"}]}],
        "_instructions": ["This attached instruction must not become a label"],
    })
    for identifier in ["ES2002a", "ES2002b"]:
        write(root / f"public/processed/ami/{identifier}/transcript.txt", f"[00:00:01] PM: Discuss {identifier}.\n")
        write(root / f"public/processed/ami/{identifier}/labels.json", {
            "_status": "done", "source": "AMI", "language": "en", "segment_count": 1,
            "decisions": [], "action_items": [], "risks": [],
        })
    write(root / "private/processed/internal/2026-09-09-team/transcript.txt", "[00:00:01] 张三: 内部原文，不应默认导入。\n")
    write(root / "private/processed/internal/2026-09-09-team/labels.json", {
        "_status": "done", "_ai_reference": {"markdown": "VENDOR_AI_REFERENCE"},
        "segment_count": 1, "decisions": [], "action_items": [], "risks": [],
    })
    return root


def prepare_fixture(tmp_path):
    source = make_source(tmp_path)
    output = source.parent / "prepared"
    report = normalize_corpus(source, output, archive_sha256="a" * 64)
    return source.parent, report


def test_canonicalization_splits_unknown_dates_and_reference_separation(tmp_path):
    corpus, report = prepare_fixture(tmp_path)
    rows = corpus_records(corpus)
    assert report["meetings"] == 4  # Manual overlay and format variant add no meetings.
    assert report["identical_manual_transcripts_merged"] == 1
    assert report["format_variants_retained_in_source"] == 1
    assert report["unknown_meeting_dates"] == 3
    assert report["source_split_counts_vcsum"] == {"train": 1}
    ami = [r for r in rows if r["source_corpus"] == "ami"]
    assert len({r["split"] for r in ami}) == 1
    assert len({r["group_id"] for r in ami}) == 1
    assert report["cross_split_group_overlap"] == []
    vcsum = next(r for r in rows if r["record_id"] == "vcsum-123")
    assert vcsum["reference_statuses"] == ["model_assisted_unreviewed"]
    payload = json.loads((corpus / "prepared" / vcsum["meeting_file"]).read_text())
    assert set(payload) == {"title", "meeting_date", "transcript"}
    assert payload["meeting_date"] is None
    assert "REFERENCE_ONLY" not in payload["transcript"]
    queue = [json.loads(line) for line in (corpus / "prepared/qa-review.jsonl").read_text().splitlines()]
    assert len(queue) == 1
    assert queue[0]["question"] is None and queue[0]["answerable"] is None
    assert queue[0]["visibility"] == "private"
    assert queue[0]["review_status"] == "pending_question_and_human_review"
    assert report["ready_human_verified_qa_cases"] == 0


def test_import_is_idempotent_default_public_only_and_reference_free(tmp_path):
    corpus, _ = prepare_fixture(tmp_path)
    store = Store(tmp_path / "business.db")
    first = import_corpus(store, corpus, split="all")
    repeated = import_corpus(store, corpus, split="all")
    assert first["created"] == 3
    assert repeated["created"] == 0 and repeated["reused"] == 3
    assert [r["meeting_id"] for r in first["meetings"]] == [r["meeting_id"] for r in repeated["meetings"]]
    for record in first["meetings"]:
        saved = store.get_meeting("local", record["meeting_id"])
        assert "REFERENCE_ONLY" not in saved["transcript"]
        assert "VENDOR_AI_REFERENCE" not in saved["transcript"]
        assert saved["meeting_date"] is None
    internal = next(r for r in corpus_records(corpus) if r["visibility"] == "private")
    with pytest.raises(ValueError, match="private"):
        import_corpus(store, corpus, record_id=internal["record_id"])
    private = import_corpus(store, corpus, record_id=internal["record_id"], include_private=True)
    assert private["created"] == 1
    assert store.get_meeting("local", private["meetings"][0]["meeting_id"])["meeting_date"] == "2026-09-09"
    assert store.list_tasks("local") == []


def test_overlong_transcript_preserved_but_not_imported(tmp_path):
    root = make_source(tmp_path)
    text = "发言人1: " + "长" * 200_001
    for relative in ["public/processed/vcsum/123/transcript.txt", "private/processed/manual/vcsum-123/transcript.txt"]:
        (root / relative).write_text(text)
    report = normalize_corpus(root, root.parent / "prepared", archive_sha256="b" * 64)
    assert report["importable_meetings"] == 3
    payload = json.loads((root.parent / "prepared/meetings/vcsum-123.json").read_text())
    assert payload["transcript"] == text
    store = Store(tmp_path / "business.db")
    with pytest.raises(ValueError, match="constraints"):
        import_corpus(store, root.parent, record_id="vcsum-123")
    assert store.list_meetings("local") == []


def test_mismatched_overlay_does_not_attach_labels_to_wrong_transcript(tmp_path):
    source = make_source(tmp_path)
    (source / "private/processed/manual/vcsum-123/transcript.txt").write_text("different meeting")
    with pytest.raises(ValueError, match="overlay"):
        normalize_corpus(source, source.parent / "prepared", archive_sha256="c" * 64)
    assert not (source.parent / "prepared").exists()


def test_source_split_overlap_is_rejected(tmp_path):
    source = make_source(tmp_path)
    write(source / "public/raw/vcsum/vcsum_data/long_test.txt", '{"av_num":"123"}\n')
    with pytest.raises(ValueError, match="multiple official splits"):
        normalize_corpus(source, source.parent / "prepared", archive_sha256="c" * 64)


def test_modified_input_or_index_not_imported(tmp_path):
    corpus, _ = prepare_fixture(tmp_path)
    target = corpus / "prepared/meetings/vcsum-123.json"
    target.write_text(target.read_text().replace("周五", "周六"))
    store = Store(tmp_path / "business.db")
    with pytest.raises(ValueError, match="changed"):
        import_corpus(store, corpus, record_id="vcsum-123")
    index = corpus / "prepared/records.jsonl"
    index.write_text(index.read_text() + "\n")
    with pytest.raises(ValueError, match="index changed"):
        import_corpus(store, corpus, record_id="vcsum-123")
    assert store.list_meetings("local") == []


def test_conversion_repeat_in_different_directory_is_byte_stable(tmp_path):
    source = make_source(tmp_path)
    normalize_corpus(source, source.parent / "prepared", archive_sha256="d" * 64)
    normalize_corpus(source, source.parent / "prepared-two", archive_sha256="d" * 64)
    first, second = source.parent / "prepared", source.parent / "prepared-two"
    assert {str(p.relative_to(first)): p.read_bytes() for p in first.rglob("*") if p.is_file()} == {
        str(p.relative_to(second)): p.read_bytes() for p in second.rglob("*") if p.is_file()}
