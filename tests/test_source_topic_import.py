"""Source-topic import integration; all transcripts and adapter results are synthetic."""

import hashlib
import json
from copy import deepcopy

import pytest
from typer.testing import CliRunner

from meeting_agent.cli import app
from meeting_agent.corpus import CORPUS_VERSION, import_corpus
from meeting_agent.schemas import TranscriptSegment
from meeting_agent.storage import Store

REFERENCE_SENTINEL = "REFERENCE_AND_SUMMARY_MUST_NOT_ENTER_MEETING"


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class RecordingStore(Store):
    def __init__(self, path):
        super().__init__(path)
        self.import_calls = []

    def import_meeting(self, workspace_id, source_key, meeting):
        self.import_calls.append((workspace_id, source_key, meeting.model_dump(mode="json")))
        return super().import_meeting(workspace_id, source_key, meeting)


@pytest.fixture
def store(tmp_path):
    database = RecordingStore(tmp_path / "business.db")
    yield database
    database.close()


@pytest.fixture
def prepared(tmp_path):
    corpus = tmp_path / "corpus"
    sources = {
        "ami": ("SYNTH01", "[00:00:01] PM: Battery lasts long. Pricing next.\n[00:00:02] ID: Yes.\n"),
        "vcsum": ("12345", "发言人1: 电池续航良好。价格两元。\n发言人2: 明白。🦉\n"),
    }
    rows, hashes = [], {}
    for name, (source_id, text) in sources.items():
        record_id = f"{name}-{source_id}"
        meeting_file = f"meetings/{record_id}.json"
        payload = {"title": f"Synthetic {name}", "meeting_date": None, "transcript": text}
        path = corpus / "prepared" / meeting_file
        dump(path, payload)
        hashes[meeting_file] = sha256(path.read_bytes())
        rows.append({"record_id": record_id, "source_corpus": name, "source_id": source_id,
            "split": "train", "visibility": "public", "importable": True,
            "meeting_file": meeting_file, "transcript_sha256": sha256(text.encode()),
            "reference_file": "references.jsonl"})
        dump(corpus / "source/public/raw" / name / "unread-summary.json",
             {"summary": REFERENCE_SENTINEL})
    records = corpus / "prepared/records.jsonl"
    records.write_text("".join(json.dumps(row) + "\n" for row in rows))
    hashes["records.jsonl"] = sha256(records.read_bytes())
    dump(corpus / "prepared/manifest.json", {"archive_sha256": "a" * 64, "artifact_sha256": hashes})
    dump(corpus / "prepared/references.jsonl", {"summary": REFERENCE_SENTINEL})
    return corpus, sources, rows


@pytest.fixture
def adapters(monkeypatch):
    state = {"calls": [], "outputs": {}, "changes": {}, "version": "synthetic-topics-v1",
             "raw_source_sha256": "b" * 64}

    def make_adapter(name):
        def align(raw_root, source_id, transcript):
            state["calls"].append((name, raw_root, source_id, transcript))
            cuts = [0, transcript.index("Pricing" if name == "ami" else "价格"),
                    transcript.index("[00:00:02]" if name == "ami" else "发言人2"), len(transcript)]
            speakers = ["PM", "PM", "ID"] if name == "ami" else ["发言人1", "发言人1", "发言人2"]
            times = [(1.1, 1.8), (2.1, 2.6), (1.7, 1.9)] if name == "ami" else [(None, None)] * 3
            segments = [TranscriptSegment(char_start=start, char_end=end, speaker=speakers[index],
                topic=f"{name}.{source_id}.topic.{[1, 2, 1][index]}",
                timestamp_start=times[index][0], timestamp_end=times[index][1])
                for index, (start, end) in enumerate(zip(cuts, cuts[1:], strict=False))]
            audit = {"version": state["version"], "raw_source_sha256": state["raw_source_sha256"],
                "transcript_sha256": sha256(transcript.encode()), "confidence": "exact",
                "alignment_method": "exact-source-render", "unaligned_transcript_chars": 0,
                "reference_regions": [{"char_start": start, "char_end": end,
                                       "do_not_forward": REFERENCE_SENTINEL}
                                      for start, end in zip(cuts, cuts[1:], strict=False)],
                "summary": REFERENCE_SENTINEL, "reference_answer": REFERENCE_SENTINEL}
            if name in state["changes"]:
                segments, audit = state["changes"][name](segments, audit)
            state["outputs"][name] = (deepcopy(segments), deepcopy(audit))
            return segments, audit
        return align

    monkeypatch.setattr("meeting_agent.ami_topics.align_ami_topics", make_adapter("ami"))
    monkeypatch.setattr("meeting_agent.vcsum_topics.align_vcsum_topics", make_adapter("vcsum"))
    return state


def test_disabled_flag_retains_original_identity_payload_and_never_invokes_adapters(prepared, store, adapters):
    corpus, sources, rows = prepared
    default = import_corpus(store, corpus)
    explicit_false = import_corpus(store, corpus, source_topics=False)
    assert default["created"] == len(rows)
    assert explicit_false["created"] == 0 and explicit_false["reused"] == len(rows)
    assert adapters["calls"] == []
    assert [row["meeting_id"] for row in default["meetings"]] == [
        row["meeting_id"] for row in explicit_false["meetings"]]
    for result, row, (_, key, payload) in zip(default["meetings"], rows, store.import_calls, strict=False):
        assert key == f"{CORPUS_VERSION}:{'a' * 64}:{row['record_id']}"
        assert "source_topics" not in result
        assert payload["segments"] == []
        assert payload["transcript"] == sources[row["source_corpus"]][1]
        assert store.get_meeting("local", result["meeting_id"])["segments"] == []


@pytest.mark.parametrize("source", ["ami", "vcsum"])
def test_exact_source_segments_survive_store_chunks_restart_and_idempotent_reimport(
    prepared, adapters, tmp_path, source,
):
    corpus, sources, rows = prepared
    row = next(row for row in rows if row["source_corpus"] == source)
    path = tmp_path / "restart.db"
    store = Store(path)
    before_bytes = (corpus / "prepared" / row["meeting_file"]).read_bytes()
    first = import_corpus(store, corpus, source_corpus=source, source_topics=True)
    identifier = first["meetings"][0]["meeting_id"]
    expected_segments, _ = adapters["outputs"][source]
    expected = [segment.model_dump(mode="json") for segment in expected_segments]
    saved = store.get_meeting("local", identifier)
    chunks = store.get_chunks("local", identifier)
    assert saved["segments"] == expected
    assert saved["transcript"] == sources[source][1]
    assert "".join(chunk.text for chunk in chunks) == sources[source][1]
    for segment in expected_segments:
        represented = [part for chunk in chunks for part in chunk.segments
                       if part.char_start < segment.char_end and part.char_end > segment.char_start]
        assert represented
        assert min(part.char_start for part in represented) == segment.char_start
        assert max(part.char_end for part in represented) == segment.char_end
        for part in represented:
            assert part.model_dump(exclude={"char_start", "char_end"}) == segment.model_dump(
                exclude={"char_start", "char_end"})
    store.close()
    reopened = Store(path)
    try:
        repeated = import_corpus(reopened, corpus, source_corpus=source, source_topics=True)
        assert repeated["created"] == 0 and repeated["reused"] == 1
        assert repeated["meetings"][0]["meeting_id"] == identifier
        assert reopened.get_meeting("local", identifier) == saved
        assert reopened.get_chunks("local", identifier) == chunks
        assert len(reopened.list_meetings("local")) == 1
    finally:
        reopened.close()
    assert (corpus / "prepared" / row["meeting_file"]).read_bytes() == before_bytes
    assert adapters["calls"] == [
        (source, corpus / "source/public/raw" / source, sources[source][0], sources[source][1])
    ] * 2


def test_source_topic_import_has_separate_identity_from_original_and_reference_free_payload(prepared, store, adapters):
    corpus, _, _ = prepared
    original = import_corpus(store, corpus)
    enriched = import_corpus(store, corpus, source_topics=True)
    original_ids = {row["meeting_id"] for row in original["meetings"]}
    enriched_ids = {row["meeting_id"] for row in enriched["meetings"]}
    assert original_ids.isdisjoint(enriched_ids)
    assert len(store.list_meetings("local")) == 4
    for identifier in original_ids:
        assert store.get_meeting("local", identifier)["segments"] == []
    for row in enriched["meetings"]:
        assert set(row["source_topics"]) == {
            "version", "raw_source_sha256", "transcript_sha256", "confidence", "alignment_method", "region_count"}
        assert row["source_topics"]["region_count"] == 3
        saved = store.get_meeting("local", row["meeting_id"])
        assert saved["segments"]
        assert REFERENCE_SENTINEL not in json.dumps(saved)
    assert REFERENCE_SENTINEL not in json.dumps(enriched)
    assert all(set(payload) == {"title", "meeting_date", "transcript", "segments"}
               for _, _, payload in store.import_calls)
    assert REFERENCE_SENTINEL not in json.dumps(store.import_calls)
    assert enriched["model_calls"] == 0


@pytest.mark.parametrize("identity_field,new_value", [
    ("version", "synthetic-topics-v2"), ("raw_source_sha256", "c" * 64),
])
def test_changed_adapter_or_raw_source_creates_new_immutable_import(prepared, store, adapters, identity_field, new_value):
    corpus, _, _ = prepared
    first = import_corpus(store, corpus, source_corpus="ami", source_topics=True)
    original = store.get_meeting("local", first["meetings"][0]["meeting_id"])
    adapters[identity_field] = new_value
    changed = import_corpus(store, corpus, source_corpus="ami", source_topics=True)
    replay = import_corpus(store, corpus, source_corpus="ami", source_topics=True)
    assert first["meetings"][0]["meeting_id"] != changed["meetings"][0]["meeting_id"]
    assert changed["created"] == 1
    assert replay["reused"] == 1 and replay["created"] == 0
    assert replay["meetings"][0]["meeting_id"] == changed["meetings"][0]["meeting_id"]
    assert store.get_meeting("local", original["meeting_id"]) == original
    assert store.import_calls[0][1] != store.import_calls[1][1]
    assert store.import_calls[1][1] == store.import_calls[2][1]


@pytest.mark.parametrize("damage", [
    "confidence", "unaligned", "empty_segments", "overlap", "out_of_range", "transcript_hash",
])
def test_later_source_alignment_failure_preflights_every_record_before_any_write(prepared, store, adapters, damage):
    corpus, _, _ = prepared

    def invalidate(segments, audit):
        if damage == "confidence":
            audit["confidence"] = "partial"
        elif damage == "unaligned":
            audit["unaligned_transcript_chars"] = 1
        elif damage == "empty_segments":
            segments = []
        elif damage == "overlap":
            segments[1] = segments[1].model_copy(update={"char_start": 0})
        elif damage == "out_of_range":
            segments[-1] = segments[-1].model_copy(update={"char_end": 10000})
        else:
            audit["transcript_sha256"] = "f" * 64
        return segments, audit

    adapters["changes"]["vcsum"] = invalidate
    with pytest.raises(ValueError):
        import_corpus(store, corpus, source_topics=True)
    assert [call[0] for call in adapters["calls"]] == ["ami", "vcsum"]
    assert store.import_calls == []
    assert store.list_meetings("local") == []


def test_changed_later_prepared_payload_also_blocks_earlier_source_import(prepared, store, adapters):
    corpus, _, rows = prepared
    changed = corpus / "prepared" / rows[1]["meeting_file"]
    changed.write_text(changed.read_text() + "\n")
    with pytest.raises(ValueError, match="changed after validation"):
        import_corpus(store, corpus, source_topics=True)
    assert [call[0] for call in adapters["calls"]] == ["ami"]
    assert store.import_calls == []
    assert store.list_meetings("local") == []


def test_cli_source_topics_flag_reaches_real_import_and_replays(prepared, adapters, tmp_path):
    corpus, _, _ = prepared
    arguments = ["import-corpus", "--corpus", str(corpus), "--data-dir", str(tmp_path / "cli"),
                 "--source", "vcsum", "--source-topics"]
    runner = CliRunner()
    first = runner.invoke(app, arguments)
    assert first.exit_code == 0, first.output
    first_payload = json.loads(first.stdout)
    second = runner.invoke(app, arguments)
    assert second.exit_code == 0, second.output
    second_payload = json.loads(second.stdout)
    assert first_payload["created"] == 1
    assert first_payload["meetings"][0]["source_topics"]["confidence"] == "exact"
    assert second_payload["reused"] == 1
    assert [call[0] for call in adapters["calls"]] == ["vcsum", "vcsum"]
