"""Controls for source-metadata ablation, without network or QA-driven tuning."""

import importlib.util
import json
from pathlib import Path

import pytest

from meeting_agent.chunking import build_hierarchy
from meeting_agent.chunking_evaluation import _children_hash, _validate_hierarchy_result
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import EvaluationProtocolError, _load_dataset, _score, _sha256
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.schemas import TranscriptSegment

SCRIPT = Path(__file__).parents[1] / "scripts/evaluate_source_topics.py"
SPEC = importlib.util.spec_from_file_location("source_topic_retrieval_runner", SCRIPT)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)
AUDIT_SPEC = importlib.util.spec_from_file_location("source_topic_retrieval_audit", SCRIPT.with_name("audit_source_topic_retrieval.py"))
auditor = importlib.util.module_from_spec(AUDIT_SPEC)
AUDIT_SPEC.loader.exec_module(auditor)


class FakeEmbedder:
    def info(self):
        return {"provider": "test", "model": "fixture", "digest": "fixture", "dimension": 2, "fingerprint": "test"}

    def embed(self, texts):
        return [[1., 0.] for text in texts]

    def stats(self):
        return {}


class FakeIndex:
    def build(self, workspace, identifier, chunks):
        return {"status": "ready", "chunk_count": len(chunks)}

    def search(self, workspace, identifier, chunks, query, *, limit, exact, filters=None):
        return [{"chunk_id": chunk.chunk_id, "score": 1 / rank, "rank": rank}
                for rank, chunk in enumerate(chunks[:limit], start=1)]


def strict_audit(text):
    return {"alignment_method": "exact-source-render", "exact_source_coordinate_verification": True,
            "confidence": "exact", "aligned_transcript_chars": len(text),
            "unaligned_transcript_chars": 0, "unaligned_transcript_lines": 0,
            "ambiguous_transcript_lines": 0, "ambiguous_topic_words": 0,
            "unaligned_rendered_source_words": 0, "errors": [], "word_alignments": [],
            "source_files_sha256": {}}


@pytest.mark.parametrize("field,value", [
    ("alignment_method", "unique-exact-lines"), ("confidence", "partial-exact"),
    ("unaligned_transcript_chars", 1), ("ambiguous_topic_words", 1),
    ("unaligned_rendered_source_words", 1), ("errors", [{"kind": "invalid_reference"}]),
])
def test_source_alignment_must_cover_the_exact_entire_transcript(field, value):
    audit = strict_audit("source")
    runner.strict_alignment(audit, "source")
    with pytest.raises(EvaluationProtocolError, match="exact complete"):
        runner.strict_alignment({**audit, field: value}, "source")


@pytest.mark.parametrize("field", ["ollama_url", "qdrant_url"])
def test_remote_services_are_rejected_before_retrieval(field):
    with pytest.raises(EvaluationProtocolError, match="local HTTP"):
        runner.local_settings(Settings(_env_file=None).model_copy(update={field: "https://external.example"}))


def test_unknown_or_already_annotated_input_is_rejected():
    for visibility, segments in (("synthetic", []), ("public", [{"topic": "injected"}])):
        data = {"meetings": [{"meeting_id": "ami-ES2000a", "source_corpus": "ami",
                              "visibility": visibility, "segments": segments}], "cases": []}
        with pytest.raises(EvaluationProtocolError, match="public AMI"):
            runner.source_subset(data)


def test_identity_allows_info_schema_extensions_but_rejects_model_drift():
    expected = {"provider": "ollama", "model": "bge-m3", "digest": "source-digest",
                "dimension": 1024, "fingerprint": "ollama:original", "cache_enabled": True}
    actual = {**expected, "options": {"num_ctx": 8192, "num_gpu": 0},
              "request_version": "ollama-api-embed-dense-v1", "normalization": "l2-float32-le-v1"}
    runner.verify_embedding_identity(actual, expected)
    for field in ("provider", "model", "digest", "dimension", "fingerprint"):
        with pytest.raises(EvaluationProtocolError, match="identity"):
            runner.verify_embedding_identity({**actual, field: "changed"}, expected)
        with pytest.raises(EvaluationProtocolError, match="identity"):
            runner.verify_embedding_identity({key: val for key, val in actual.items() if key != field}, expected)


def test_metadata_comparison_is_not_allowed_to_drift_its_baseline():
    item = {key: 1 for key in ("children_sha256", "parent_intervals_sha256", "child_count", "parent_count")}
    runner.verify_baseline_build(item, item)
    with pytest.raises(EvaluationProtocolError, match="child_count"):
        runner.verify_baseline_build({**item, "child_count": 2}, item)
    item = {key: 1 for key in ("candidate_ranking_sha256", "evidence", "gold_spans", "context_all_evidence",
                              "context_span_recall", "candidate_span_recall_at_20", "context_chars")}
    with pytest.raises(EvaluationProtocolError, match="evidence"):
        runner.verify_baseline_case({**item, "evidence": 2}, item)


def test_end_to_end_preserves_sources_and_negative_cases_and_snapshots_before_queries(tmp_path, monkeypatch):
    transcript = "[00:00:01] Alice: The budget is approved.\n[00:00:02] Bob: The schedule is Friday.\n"
    meeting_id = "ami-ES2000a"
    meeting = {"meeting_id": meeting_id, "source_record_id": meeting_id, "source_corpus": "ami",
               "visibility": "public", "group_id": "ami:ES2000", "benchmark_split": "dev",
               "language": "en", "transcript": transcript, "transcript_sha256": _sha256(transcript), "title": "fixture"}
    start = transcript.index("approved")
    cases = [{"case_id": name, "meeting_id": meeting_id, "benchmark_split": "dev", "question": question,
              "expected": {"type": expected, "gold_spans": spans}} for name, question, expected, spans in (
                  ("answer", "What is the budget?", "answer", [{"char_start": start, "char_end": start + 8, "quote": "approved"}]),
                  ("absent", "What is the absent warranty?", "abstain", []))]
    dataset = tmp_path / "dataset.json"
    dataset.write_text(json.dumps({"meetings": [meeting], "cases": cases}))
    _, dataset_hash = _load_dataset(dataset)
    settings = runner.local_settings(Settings(_env_file=None, data_dir=tmp_path / "runtime"))
    retriever = RetrievalService(settings, index=FakeIndex(), embedder=FakeEmbedder())
    hierarchy = build_hierarchy(meeting_id, transcript, config=runner.CONFIG, embedder=retriever.embedder)
    build = {"arm": "semantic_topic", "source_meeting_id": meeting_id,
             "children_sha256": _children_hash(hierarchy.children), "child_count": len(hierarchy.children),
             "parent_count": len(hierarchy.parents),
             "parent_intervals_sha256": runner.digest([(p.char_start, p.char_end) for p in hierarchy.parents])}
    baseline_cases = []
    for case in cases:
        evidence, diagnostics = retriever.retrieve_hierarchy("fixture", meeting_id, hierarchy, case["question"], [], mode="hybrid", top_k=6, max_chars=6000)
        candidates = _validate_hierarchy_result(hierarchy, evidence, diagnostics, "hybrid", meeting_id, transcript, 6000, case["question"])
        baseline_cases.append({"case_id": case["case_id"], "arms": {"semantic_topic": {
            **_score(case, candidates, evidence), "candidate_ranking_sha256": runner.digest(diagnostics["candidate_ranks"])}}})
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"status": "completed", "dataset": {"sha256": dataset_hash},
        "protocol": {"mode": "hybrid", "semantic_backend": "embedding"},
        "embedding": retriever.embedder.info(), "builds": [build], "cases": baseline_cases}))
    boundary = transcript.index("[00:00:02]")
    segments = [TranscriptSegment(char_start=0, char_end=boundary, speaker="Alice", topic="source-topic-1", timestamp_start=1),
                TranscriptSegment(char_start=boundary, char_end=len(transcript), speaker="Bob", topic="source-topic-2", timestamp_start=2)]
    monkeypatch.setattr(runner, "align_ami_topics", lambda *args, **kwargs: (segments, strict_audit(transcript)))
    output = tmp_path / "report/retrieval.json"
    preregistration = runner.prepare(dataset, tmp_path, baseline, output, tmp_path / "runtime")
    assert not output.exists()
    assert (output.parent / "source/scripts/evaluate_source_topics.py").exists()
    assert json.loads(preregistration.read_text())["answer_count"] == 1
    report = runner.execute(preregistration, retriever=retriever, require_snapshot=False)
    assert report["status"] == "completed"
    assert len(report["cases"]) == 2
    for row in report["cases"]:
        assert row["arms"]["unmarked_v2"]["historical_retrieval_exact_match"]
        for arm in runner.ARMS:
            for chunk in row["arms"][arm]["returned_source_contexts"]:
                assert chunk["text"] == transcript[chunk["char_start"]:chunk["char_end"]]
    negative = report["cases"][1]["arms"]["source_topics_v2"]
    assert negative["context_all_evidence"] is None
    assert negative["context_chars"] > 0
    assert auditor.check_report(output)["arm_result_count"] == 4
    tampered = tmp_path / "tampered.json"
    report["cases"][0]["arms"]["source_topics_v2"]["context_all_evidence"] = False
    tampered.write_text(json.dumps(report))
    with pytest.raises(AssertionError):
        auditor.check_report(tampered)
    with pytest.raises(EvaluationProtocolError, match="overwrite"):
        runner.execute(preregistration, retriever=retriever, require_snapshot=False)
    dataset.write_text("tampered")
    with pytest.raises(EvaluationProtocolError, match="frozen input changed"):
        runner.verify_registration(json.loads(preregistration.read_text()), require_snapshot=False)
