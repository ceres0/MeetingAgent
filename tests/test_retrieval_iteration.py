"""Protocol integrity for staged known-regression experiments, without network."""

import hashlib
import json
import sqlite3
import struct
from pathlib import Path

import pytest

from meeting_agent.chunking_evaluation import evaluate_chunking
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import EvaluationProtocolError
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.retrieval_iteration import (
    ReadOnlyEmbeddingCache,
    evaluate_packing_round,
)


class FixtureEmbedder:
    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]

    def info(self):
        return {"provider": "synthetic", "model": "fixture", "fingerprint": "fixture", "dimension": 2}


class FixtureIndex:
    def build(self, workspace, meeting_id, children):
        return {"status": "ready"}

    def search(self, workspace, meeting_id, children, question, *, limit, exact, filters=None):
        return [{"chunk_id": child.chunk_id, "rank": rank, "score": 1.0 / rank}
                for rank, child in enumerate(filter_chunks(children, filters)[:limit], 1)]


def fixture_packer(hierarchy, candidates, question, *, policy, temporal, **limits):
    assert "PRIVATE_QUESTION" in question
    assert policy in {"coalesced", "coverage"}
    assert isinstance(temporal, bool)
    evidence, packing = pack_parent_context(hierarchy, candidates, question, **limits)
    packing["source_text"] = "PRIVATE_LEAK"
    packing["aspects"] = ["PRIVATE_QUESTION"]
    return evidence, packing


@pytest.fixture
def fixture(tmp_path):
    meetings, cases = [], []
    for split in ("dev", "test"):
        identifier = "synthetic-" + split
        transcript = f"Alice: PRIVATE_SOURCE_{split} The budget is approved.\r\nBob: Delivery Friday.\r\n"
        first_end = transcript.index("Bob:")
        meetings.append({"meeting_id": identifier, "group_id": identifier, "benchmark_split": split,
                         "language": "en", "visibility": "synthetic", "title": "PRIVATE_TITLE",
                         "transcript": transcript, "transcript_sha256": hashlib.sha256(transcript.encode()).hexdigest(),
                         "segments": [{"char_start": 0, "char_end": first_end, "speaker": "Alice", "topic": "PRIVATE_TOPIC", "timestamp_start": 0},
                                      {"char_start": first_end, "char_end": len(transcript), "speaker": "Bob", "topic": "PRIVATE_TOPIC", "timestamp_start": 60}]})
        quote = "budget is approved"
        start = transcript.index(quote)
        cases.append({"case_id": "answer-" + split, "meeting_id": identifier, "benchmark_split": split,
                      "question": "PRIVATE_QUESTION what was approved?", "retrieval_filters": {"speaker": "Alice"},
                      "expected": {"type": "answer", "required_facts": ["PRIVATE_FACT"],
                                   "gold_spans": [{"quote": quote, "char_start": start, "char_end": start + len(quote)}]}})
        cases.append({"case_id": "abstain-" + split, "meeting_id": identifier, "benchmark_split": split,
                      "question": "PRIVATE_QUESTION what is absent?", "expected": {"type": "abstain", "gold_spans": []}})
    data = {"dataset_id": "iteration-fixture", "meetings": meetings, "cases": cases,
            "human_verified": False, "annotation_provenance": "synthetic diagnostic"}
    dataset, baseline, output = [tmp_path / name for name in ("dataset.json", "baseline.json", "iteration.json")]
    dataset.write_text(json.dumps(data))
    settings = Settings(_env_file=None, data_dir=tmp_path / "runtime")
    embedder = FixtureEmbedder()
    retriever = RetrievalService(settings, embedder=embedder, index=FixtureIndex())
    reference = evaluate_chunking(dataset, baseline, settings, mode="hybrid", semantic_backend="embedding",
                                  retrieval_service=retriever, progress_callback=lambda _: None)
    assert reference["status"] == "completed"
    return dataset, baseline, output, embedder


def run(fixture, **overrides):
    dataset, baseline, output, embedder = fixture
    return evaluate_packing_round(dataset, baseline, output.parent / "unused.db", output,
                                   embedder=embedder, packer=overrides.pop("packer", fixture_packer),
                                   progress_callback=lambda _: None, **overrides)


def test_round_exact_replays_every_case_and_records_immutable_sources(fixture):
    report = run(fixture)
    assert report["status"] == "completed"
    assert report["baseline_replay_verified_count"] == 8
    assert len(report["negative_cases"]) == 2
    assert len(report["cases"]) == 4
    assert report["protocol"]["max_context_chars"] == 6000
    assert report["protocol"]["candidate_limit"] == 20
    assert report["protocol"]["data_role"].startswith("known regression")
    for comparison in report["comparisons"].values():
        assert comparison["passes_regression_acceptance"] is True
        assert comparison["production_promotion_approved"] is False
        assert comparison["complete_case_losses"] == []
        assert comparison["metrics"]["context_span_recall"]["independent_group_count"] == 2
    snapshot = report["source_snapshot"]
    root = Path(snapshot["path"])
    for path, digest in snapshot["files"].items():
        assert hashlib.sha256((root / path).read_bytes()).hexdigest() == digest
    serialized = fixture[2].read_text()
    for private in ("PRIVATE_SOURCE", "PRIVATE_QUESTION", "PRIVATE_TOPIC", "PRIVATE_FACT", "PRIVATE_LEAK", "PRIVATE_TITLE"):
        assert private not in serialized
    with pytest.raises(FileExistsError):
        run(fixture)


@pytest.mark.parametrize("tamper", ["text", "metadata", "lines", "duplicates", "budget"])
def test_invalid_contexts_stay_visible_and_cannot_pass_acceptance(fixture, tamper):
    def damaged(*args, **kwargs):
        evidence, packing = fixture_packer(*args, **kwargs)
        assert evidence
        if tamper == "text":
            evidence[0] = evidence[0].model_copy(update={"text": "PRIVATE_DAMAGE"})
        elif tamper == "metadata":
            evidence[0] = evidence[0].model_copy(update={"speaker": "fabricated"})
        elif tamper == "lines":
            evidence[0] = evidence[0].model_copy(update={"line_start": 999})
        elif tamper == "duplicates":
            evidence.append(evidence[0])
        else:
            evidence *= 100
        return evidence, packing
    report = run(fixture, packer=damaged)
    assert report["status"] == "completed_with_errors"
    assert report["baseline_replay_verified_count"] == 8
    for comparison in report["comparisons"].values():
        assert comparison["passes_regression_acceptance"] is False
        assert len(comparison["excluded_case_ids"]) == 4
    assert "PRIVATE_DAMAGE" not in fixture[2].read_text()


@pytest.mark.parametrize("tamper", ["dataset", "hash", "fallback", "budget", "candidate_hash", "context"])
def test_changed_baseline_or_reconstruction_is_rejected(fixture, tamper):
    baseline = json.loads(fixture[1].read_text())
    if tamper == "dataset":
        baseline["dataset"]["sha256"] = "changed"
    elif tamper == "hash":
        next(row for row in baseline["builds"] if row["arm"] == "semantic_topic")["children_sha256"] = "changed"
    elif tamper == "fallback":
        baseline["protocol"]["fallback"] = True
    elif tamper == "budget":
        baseline["protocol"]["max_context_chars"] = 9000
    elif tamper == "candidate_hash":
        baseline["cases"][0]["arms"]["semantic_topic"]["candidate_ranking_sha256"] = "changed"
    else:
        baseline["cases"][0]["arms"]["semantic_topic"]["context_chars"] += 1
    fixture[1].write_text(json.dumps(baseline))
    if tamper == "context":
        report = run(fixture)
        assert report["status"] == "completed_with_errors"
        assert report["baseline_replay_verified_count"] == 7
    else:
        with pytest.raises(EvaluationProtocolError):
            run(fixture)
        assert json.loads(fixture[2].read_text())["status"] == "failed"


def test_cache_is_exact_readonly_and_missing_vectors_fail(tmp_path):
    path = tmp_path / "cache.db"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE embedding_cache (fingerprint TEXT, text_hash TEXT, vector BLOB)")
    connection.execute("INSERT INTO embedding_cache VALUES (?, ?, ?)",
                       ("fixture", hashlib.sha256(b"known").hexdigest(), struct.pack("<2f", 1.0, 0.5)))
    connection.commit()
    connection.close()
    cache = ReadOnlyEmbeddingCache(path, "fixture", 2)
    try:
        assert cache.embed(["known"]) == [[1.0, 0.5]]
        with pytest.raises(sqlite3.OperationalError):
            cache.connection.execute("DELETE FROM embedding_cache")
        with pytest.raises(EvaluationProtocolError, match="Missing exact cached vector"):
            cache.embed(["PRIVATE_MISSING"])
        identity = cache.identity()
        assert identity["cache_misses"] == 1
        assert identity["network_requests"] == 0
        assert identity["unique_vectors_used"] == 1
    finally:
        cache.close()
