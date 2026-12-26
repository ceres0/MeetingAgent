"""Checks causal controls and source scoring, without fitting fixture results."""

import copy
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import pytest

from meeting_agent.chunking_evaluation import (
    COMPARISONS,
    _arm_configs,
    _context_efficiency,
    _delta_stats,
    evaluate_chunking,
)
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import EvaluationDatasetError, _load_dataset
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.schemas import Chunk


def _fixture_data():
    meetings, cases = [], []
    for split in ("dev", "test"):
        source_id = f"synthetic-{split}"
        lines = [
            f"Alice: PRIVATE_SOURCE_{split} budget was accepted.\n",
            "Bob: PRIVATE_SOURCE alternate funding needs a review.\n",
            "Alice: PRIVATE_SOURCE delivery is scheduled for Friday.\n",
        ]
        transcript = "".join(lines)
        segments = []
        offset = 0
        for ordinal, line in enumerate(lines):
            segments.append({"char_start": offset, "char_end": offset + len(line),
                             "speaker": "Alice" if ordinal % 2 == 0 else "Bob",
                             "timestamp_start": ordinal * 60, "timestamp_end": ordinal * 60 + 59,
                             "topic": "PRIVATE_TOPIC_budget" if ordinal < 2 else "PRIVATE_TOPIC_delivery"})
            offset += len(line)
        meetings.append({"meeting_id": source_id, "group_id": source_id, "benchmark_split": split,
                         "language": "en", "visibility": "synthetic", "title": "Private title",
                         "transcript": transcript, "segments": segments,
                         "transcript_sha256": hashlib.sha256(transcript.encode()).hexdigest()})
        quote = "budget was accepted"
        start = transcript.index(quote)
        cases.append({"case_id": f"answer-{split}", "meeting_id": source_id, "benchmark_split": split,
                      "question": "PRIVATE_QUESTION what budget was accepted?", "tags": ["decision", "filtered"],
                      "retrieval_filters": {"speaker": "Alice", "topic": "PRIVATE_TOPIC_budget", "timestamp_end": 59},
                      "expected": {"type": "answer", "required_facts": ["PRIVATE_GOLD_FACT"],
                                   "gold_spans": [{"char_start": start, "char_end": start + len(quote), "quote": quote}]}})
        cases.append({"case_id": f"abstain-{split}", "meeting_id": source_id, "benchmark_split": split,
                      "question": "PRIVATE_QUESTION absent warranty identifier?", "tags": ["missing_detail"],
                      "expected": {"type": "abstain", "gold_spans": []}})
    return {"dataset_id": "synthetic-ablation-test", "human_verified": False,
            "annotation_provenance": "synthetic diagnostic; not independent human ground truth",
            "frozen_before_retrieval_results": True, "meetings": meetings, "cases": cases}


class SpyRetriever(RetrievalService):
    def __init__(self, settings, **kwargs):
        super().__init__(settings, **kwargs)
        self.calls = []
        self.tamper = None

    def retrieve_hierarchy(self, workspace, meeting_id, hierarchy, question, planned_queries, **kwargs):
        self.calls.append({"workspace": workspace, "meeting_id": meeting_id, "hierarchy": hierarchy,
                           "question": question, "planned_queries": planned_queries, **kwargs})
        evidence, diagnostics = super().retrieve_hierarchy(
            workspace, meeting_id, hierarchy, question, planned_queries, **kwargs,
        )
        if self.tamper:
            return self.tamper(hierarchy.config, evidence, diagnostics)
        return evidence, diagnostics

    def index_meeting(self, *args, **kwargs):
        raise AssertionError("evaluator must index the chosen children without rebuilding them")

    def close(self):
        raise AssertionError("injected retriever is caller owned")


class FakeEmbedder:
    def __init__(self):
        self.calls = []

    def info(self):
        return {"model": "fixture-embedding", "digest": "known", "dimension": 2,
                "fingerprint": "known", "private_body": "PRIVATE_PROVIDER"}

    def embed(self, texts):
        self.calls.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    def stats(self):
        return {"calls": len(self.calls)}


class FakeIndex:
    def __init__(self):
        self.builds = []

    def build(self, workspace, meeting_id, chunks):
        self.builds.append((workspace, meeting_id, chunks))
        return {"status": "ready", "index_version": "fake", "chunk_count": len(chunks),
                "unsafe": "PRIVATE_INDEX"}

    def search(self, workspace, meeting_id, chunks, query, *, limit, exact, filters=None):
        assert exact is True
        return [{"chunk_id": chunk.chunk_id, "score": 1.0 / rank, "rank": rank}
                for rank, chunk in enumerate(filter_chunks(chunks, filters)[:limit], start=1)]


@pytest.fixture
def fixture(tmp_path):
    path = tmp_path / "source.json"
    path.write_text(json.dumps(_fixture_data()), encoding="utf-8")
    settings = Settings(_env_file=None, data_dir=tmp_path / "runtime")
    return path, tmp_path / "report.json", settings, SpyRetriever(settings)


def _run(fixture, **kwargs):
    path, output, settings, retriever = fixture
    return evaluate_chunking(path, output, settings, retrieval_service=retriever,
                             progress_callback=lambda _: None, **kwargs)


def test_arms_change_only_the_declared_variable():
    configs = {name: asdict(config) for name, config in _arm_configs("lexical", 6000).items()}
    expected = {
        "parent_child_value": {"parent_strategy"},
        "semantic_child_with_window": {"child_strategy"},
        "semantic_child_with_topic": {"child_strategy"},
        "topic_parent_with_turn": {"parent_strategy"},
        "topic_parent_with_semantic": {"parent_strategy"},
        "topic_overlap": {"overlap_turns"},
    }
    for comparison, (before, after, _) in COMPARISONS.items():
        changed = {key for key in configs[before] if configs[before][key] != configs[after][key]}
        assert changed == expected[comparison]


def test_fixed_controls_rankings_source_privacy_and_paired_reports(fixture):
    report = _run(fixture)
    assert report["status"] == "completed"
    assert len(fixture[-1].calls) == 4 * 6
    assert report["protocol"]["candidate_limit"] == 20
    assert report["protocol"]["max_context_chars"] == 6000
    assert report["source_sha256"]["parent_context.py"]
    assert report["dataset"]["human_verified"] is False
    for call in fixture[-1].calls:
        assert call["workspace"] == report["workspace_id"]
        assert call["planned_queries"] == []
        assert call["top_k"] == 6
        assert call["max_chars"] == 6000
        assert "PRIVATE_QUESTION" in call["question"]
    for case in report["cases"]:
        for child in ("turn", "semantic"):
            ranks = {result["candidate_ranking_sha256"] for name, result in case["arms"].items()
                     if name.startswith(child + "_")}
            assert len(ranks) == 1
    for strategy in report["strategies"].values():
        assert set(strategy["by_split"]) == {"dev", "test"}
        assert strategy["summary"]["error_count"] == 0
        assert strategy["summary"]["mean_retrieval_ms"] >= 0
        assert strategy["summary"]["mean_context_redundancy"] == 0
    pair = report["paired_comparisons"]["parent_child_value"]
    assert pair["case_count"] == 4
    assert len(pair["case_deltas"]) == 4
    assert pair["metrics"]["context_span_recall"]["count"] == 2
    assert set(pair["by_split"]) == {"dev", "test"}
    serialized = fixture[1].read_text()
    assert json.loads(serialized) == report
    for private in ("PRIVATE_SOURCE", "PRIVATE_TOPIC", "PRIVATE_QUESTION", "PRIVATE_GOLD", "Private title"):
        assert private not in serialized


def test_gold_cannot_change_children_queries_or_rankings(fixture):
    before = _run(fixture)
    data = json.loads(fixture[0].read_text())
    for case in data["cases"]:
        if case["expected"]["type"] == "answer":
            meeting = next(row for row in data["meetings"] if row["meeting_id"] == case["meeting_id"])
            quote = "delivery is scheduled for Friday"
            start = meeting["transcript"].index(quote)
            case["expected"]["gold_spans"] = [{"char_start": start, "char_end": start + len(quote), "quote": quote}]
    fixture[0].write_text(json.dumps(data))
    after = _run(fixture)
    for old, new in zip(before["cases"], after["cases"], strict=True):
        assert old["question_sha256"] == new["question_sha256"]
        for arm in old["arms"]:
            assert old["arms"][arm]["candidate_ranking_sha256"] == new["arms"][arm]["candidate_ranking_sha256"]
    assert [row["children_sha256"] for row in before["builds"]] == [row["children_sha256"] for row in after["builds"]]


@pytest.mark.parametrize("tamper", ["fallback", "question", "source", "budget", "rankings"])
def test_invalid_protocol_arm_is_visible_and_excluded_from_pairing(fixture, tamper):
    def alter(config, evidence, diagnostics):
        if config.parent_strategy != "topic" or config.child_strategy != "turn":
            return evidence, diagnostics
        if tamper == "fallback":
            diagnostics["fallback"] = True
        elif tamper == "question":
            diagnostics["query_routes"][0]["query"] = "tampered question"
        elif tamper == "source" and evidence:
            evidence[0] = evidence[0].model_copy(update={"text": "PRIVATE_CHANGED_SOURCE"})
        elif tamper == "budget" and evidence:
            evidence = evidence * 100
        elif tamper == "rankings":
            diagnostics["candidate_ranks"] = []
            diagnostics["candidate_ids"] = []
        return evidence, diagnostics

    fixture[-1].tamper = alter
    report = _run(fixture)
    assert report["status"] == "completed_with_errors"
    assert report["strategies"]["turn_topic"]["summary"]["error_count"] >= 1
    assert report["paired_comparisons"]["parent_child_value"]["case_count"] < 4
    assert "PRIVATE_CHANGED_SOURCE" not in fixture[1].read_text()


def test_split_selects_only_its_meetings_and_keeps_filters_unchanged(fixture):
    report = _run(fixture, split="test")
    assert report["dataset"]["selected_case_count"] == 2
    assert {row["source_meeting_id"] for row in report["builds"]} == {"synthetic-test"}
    calls = [call for call in fixture[-1].calls if call["filters"] is not None]
    assert len(calls) == 6
    assert all(call["filters"].model_dump(exclude_none=True) == {
        "speaker": "Alice", "topic": "PRIVATE_TOPIC_budget", "timestamp_end": 59.0,
    } for call in calls)


def test_vector_indexes_are_reused_per_child_representation(fixture):
    index, embedder = FakeIndex(), FakeEmbedder()
    retriever = SpyRetriever(fixture[2], index=index, embedder=embedder)
    fixture = (*fixture[:3], retriever)
    report = _run(fixture, mode="hybrid")
    assert report["status"] == "completed"
    # Short turns have identical turn/semantic source representations, so index
    # reuse can be even broader than the mandatory same-child-strategy reuse.
    assert len(index.builds) <= 4
    assert len(index.builds) == len({(row["source_meeting_id"], row["children_sha256"]) for row in report["builds"]})
    assert all("PRIVATE_QUESTION" in text for text in embedder.calls)
    assert "PRIVATE_PROVIDER" not in fixture[1].read_text()
    assert "PRIVATE_INDEX" not in fixture[1].read_text()


def test_source_union_precision_and_redundancy_do_not_double_count():
    def chunk(identifier, start, end):
        return Chunk(chunk_id=identifier, meeting_id="m", ordinal=1, text="x" * (end - start),
                     char_start=start, char_end=end, line_start=1, line_end=1)
    case = {"expected": {"type": "answer", "gold_spans": [
        {"char_start": 2, "char_end": 6}, {"char_start": 4, "char_end": 8},
    ]}}
    scored = _context_efficiency(case, [chunk("a", 0, 8), chunk("b", 4, 10)])
    assert scored["context_unique_chars"] == 10
    assert scored["context_gold_chars"] == 6
    assert scored["gold_character_precision"] == 0.6
    assert scored["context_redundancy"] == pytest.approx(4 / 14)
    assert _context_efficiency(case, [])["gold_character_precision"] == 0
    assert _delta_stats([0.0, 1.0, -1.0])["mean_delta"] == 0


def test_invalid_gold_is_rejected_before_retrieval(fixture):
    data = copy.deepcopy(_fixture_data())
    data["cases"][0]["expected"]["gold_spans"][0]["char_start"] += 1
    fixture[0].write_text(json.dumps(data))
    with pytest.raises(EvaluationDatasetError):
        _run(fixture)
    assert not fixture[-1].calls


def test_checked_in_fixture_is_source_valid_and_explicitly_diagnostic():
    path = Path(__file__).parents[1] / "data/eval/chunking-v1.json"
    data, _ = _load_dataset(path)
    assert data["human_verified"] is False
    assert "synthetic" in data["annotation_provenance"].lower()
    assert {row["benchmark_split"] for row in data["meetings"]} == {"dev", "test"}
    assert any(case.get("retrieval_filters") for case in data["cases"])
