"""Selection isolation and fixed regression protocol using source-only fixtures."""

import json
from pathlib import Path

import pytest

from meeting_agent import semantic_chunking_evaluation as evaluator
from meeting_agent.boundary_evaluation import (
    BASELINE_ID,
    PROTOCOL_VERSION,
    SELECTION_RULE,
    _serialize_arms,
    _source_hashes,
    canonical_hash,
    default_arms,
    file_hash,
)
from meeting_agent.chunking import ChunkHierarchy, ChunkingConfig, build_hierarchy
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import EvaluationProtocolError, _sha256
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.metadata_filters import filter_chunks


class FakeEmbedder:
    def info(self):
        return {"provider": "test", "model": "fixture-embedding", "digest": "known",
                "dimension": 2, "fingerprint": "known", "cache_enabled": False}

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]

    def stats(self):
        return {}


class FakeIndex:
    def __init__(self):
        self.builds = []
        self.searches = []

    def build(self, workspace, identifier, chunks):
        self.builds.append((workspace, identifier, chunks))
        return {"status": "ready", "index_version": "fake", "chunk_count": len(chunks)}

    def search(self, workspace, identifier, chunks, query, *, limit, exact, filters=None):
        self.searches.append((workspace, identifier, chunks, query, limit, exact))
        return [{"chunk_id": chunk.chunk_id, "score": 1.0 / rank, "rank": rank}
                for rank, chunk in enumerate(filter_chunks(chunks, filters)[:limit], start=1)]


class SpyRetriever(RetrievalService):
    def __init__(self, settings):
        super().__init__(settings, index=FakeIndex(), embedder=FakeEmbedder())
        self.calls = []
        self.tamper = None

    def retrieve_hierarchy(self, workspace, identifier, hierarchy, question, planned_queries, **kwargs):
        self.calls.append((workspace, identifier, hierarchy, question, planned_queries, kwargs))
        evidence, trace = super().retrieve_hierarchy(workspace, identifier, hierarchy,
                                                    question, planned_queries, **kwargs)
        if self.tamper:
            trace = self.tamper(trace)
        return evidence, trace

    def retrieve_aspects(self, *args, **kwargs):
        raise AssertionError("Fixed regression cannot call aspect retrieval.")

    def close(self):
        raise AssertionError("Injected retriever remains caller owned.")


def _write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def _selection(tmp_path, family="v3"):
    arms = default_arms(family)
    winner = "refined_balanced" if family == "refined" else "balanced"
    grid = _serialize_arms(arms)
    common = {"protocol_version": PROTOCOL_VERSION, "configuration_grid": grid,
              "configuration_family": family,
              "configuration_grid_sha256": canonical_hash(grid), "manifest_sha256": "source-manifest",
              "source_code_sha256": _source_hashes(family), "embedding_identity": FakeEmbedder().info()}
    reports = {}
    for split in ("dev", "test"):
        names = list(arms) if split == "dev" else [BASELINE_ID, winner,
                                                  *(name for name, arm in arms.items() if arm.source_assisted)]
        reports[split] = tmp_path / f"boundary-{split}.json"
        report = {**common, "split": split, "active_arms": names,
                  "meetings": [{"meeting_id": f"boundary-{split}", "group_id": f"boundary-{split}",
                                "arms": {name: {"parent": {}} for name in names}}],
                  "summary": {name: {"meetings": 1,
                                     "parent_macro_tolerant_f1": 1.0 if name == winner else .5,
                                     "parent_macro_window_diff": 0.0,
                                     "parent_macro_fragmentation_excess": 0}
                              for name in names}}
        _write_json(reports[split], report)
    selected = {"protocol_version": PROTOCOL_VERSION, "selection_rule": SELECTION_RULE,
                "configuration_family": family,
                "manifest_sha256": "source-manifest", "config_grid_sha256": canonical_hash(grid),
                "source_code_sha256": _source_hashes(family), "winner": winner, "winner_config": grid[winner],
                "dev_report_path": str(reports["dev"]), "dev_report_sha256": file_hash(reports["dev"]),
                "test_evaluation_started_at": "2026-09-15T00:00:00Z",
                "test_report_path": str(reports["test"]), "embedding_identity": FakeEmbedder().info()}
    path = tmp_path / "selection.json"
    _write_json(path, selected)
    return path


def _dataset():
    meetings, cases = [], []
    for split in ("dev", "test"):
        lines = [f"Alice: PRIVATE_SOURCE_{split} budget proposal is approved?\n",
                 "Bob: Yes, with the funding condition.\n",
                 "Alice: PRIVATE_SOURCE delivery is scheduled for Friday.\n"]
        transcript = "".join(lines)
        identifier = f"source-{split}"
        meetings.append({"meeting_id": identifier, "title": "PRIVATE_TITLE", "group_id": identifier,
                         "benchmark_split": split, "transcript": transcript, "language": "en",
                         "visibility": "synthetic", "transcript_sha256": _sha256(transcript)})
        quote = "funding condition"
        start = transcript.index(quote)
        cases.append({"case_id": f"answer-{split}", "meeting_id": identifier, "benchmark_split": split,
                      "question": "PRIVATE_QUESTION budget funding condition?", "tags": ["condition"],
                      "expected": {"type": "answer", "required_facts": ["PRIVATE_GOLD"],
                                   "gold_spans": [{"char_start": start, "char_end": start + len(quote), "quote": quote}]}})
        cases.append({"case_id": f"abstain-{split}", "meeting_id": identifier, "benchmark_split": split,
                      "question": "PRIVATE_QUESTION absent warranty identifier?", "tags": ["missing"],
                      "expected": {"type": "abstain", "gold_spans": []}})
    return {"dataset_id": "known-regression-fixture", "meetings": meetings, "cases": cases}


@pytest.fixture
def fixture(tmp_path):
    dataset = tmp_path / "qa.json"
    _write_json(dataset, _dataset())
    selection = _selection(tmp_path)
    settings = Settings(_env_file=None, data_dir=tmp_path / "runtime")
    retriever = SpyRetriever(evaluator.frozen_settings(settings))
    return dataset, tmp_path / "report.json", selection, settings, retriever


def _run(fixture, **kwargs):
    dataset, output, selection, settings, retriever = fixture
    return evaluator.evaluate_semantic_chunking(dataset, output, settings, selection_path=selection,
        retrieval_service=retriever, progress_callback=lambda _: None, **kwargs)


def test_frozen_controls_all_arms_and_actual_negative_context(fixture):
    report = _run(fixture)
    retriever = fixture[-1]
    assert report["status"] == "completed"
    assert len(retriever.calls) == 16
    assert report["dataset"]["reused_regression_not_blind"] is True
    assert report["boundary_selection"]["boundary_test_complete"] is True
    for workspace, identifier, hierarchy, question, planned, kwargs in retriever.calls:
        assert workspace == report["workspace_id"]
        assert all(child.meeting_id == identifier for child in hierarchy.children)
        assert "PRIVATE_QUESTION" in question
        assert planned == []
        assert kwargs == {"mode": "hybrid", "top_k": 6, "max_chars": 6000, "filters": None}
    assert len(retriever.index.builds) == 6  # three representations, two sources
    for row in report["cases"]:
        a, b = (row["arms"][name] for name in evaluator.ARMS[2:])
        assert a["candidate_ranking_sha256"] == b["candidate_ranking_sha256"]
        for result in row["arms"].values():
            assert result["context_budget_occupancy"] == result["context_chars"] / 6000
            assert "unbounded_reachable_parents" in result
            if not row["answerable"]:
                assert result["context_nonempty"] is True
                assert result["context_chars"] > 0
                assert result["context_all_evidence"] is None
    serialized = fixture[1].read_text()
    for private in ("PRIVATE_SOURCE", "PRIVATE_TITLE", "PRIVATE_QUESTION", "PRIVATE_GOLD"):
        assert private not in serialized
    assert json.loads(serialized) == report
    assert report["source_sha256"]["chunk_transforms.py"]
    assert report["paired_comparisons"]["dependency_overlap"]["metrics"]["context_all_evidence"]["count"] == 2


def test_preregistration_precedes_first_qa_read(fixture, monkeypatch):
    original = evaluator._load_dataset
    def guarded(path):
        frozen = json.loads(fixture[1].with_suffix(".preregistration.json").read_text())
        assert frozen["protocol"]["query_policy"] == "original_question_only"
        assert frozen["protocol"]["selected_config"]["semantic_backend"] == "embedding"
        assert frozen["source_sha256"]
        return original(path)
    monkeypatch.setattr(evaluator, "_load_dataset", guarded)
    _run(fixture)


def test_refined_family_uses_its_selected_config_and_builder(fixture):
    _selection(fixture[2].parent, family="refined")
    config, selection = evaluator.load_boundary_selection(fixture[2])
    assert type(config).__name__ == "RefinedSemanticChunkingConfig"
    assert selection["configuration_family"] == "refined"
    assert selection["selected_builder"].endswith("refined_semantic_chunking.build_refined_semantic_hierarchy")
    report = _run(fixture)
    assert report["status"] == "completed"
    assert report["protocol"]["arms"] == [
        "baseline_v2", "selected_plain", "selected_context", "selected_context_overlap"]
    assert report["protocol"]["configuration_family"] == "refined"
    assert report["protocol"]["selected_config"]["short_context_chars"] == config.short_context_chars
    for name in ("schemas.py", "semantic_chunking.py", "refined_semantic_chunking.py"):
        assert report["source_sha256"][name] == file_hash(Path(evaluator.__file__).with_name(name))
    selected_builds = [row for row in report["builds"] if row["arm"] == "selected_plain"]
    assert all(row["chunking"]["version"] == "semantic-hierarchy-v3.1" for row in selected_builds)


def test_gold_changes_only_scores(fixture):
    before = _run(fixture)
    data = json.loads(fixture[0].read_text())
    for case in data["cases"]:
        if case["expected"]["type"] == "answer":
            transcript = next(row["transcript"] for row in data["meetings"] if row["meeting_id"] == case["meeting_id"])
            quote = "Friday"
            start = transcript.index(quote)
            case["expected"]["gold_spans"] = [{"char_start": start, "char_end": start + len(quote), "quote": quote}]
    _write_json(fixture[0], data)
    next_fixture = (fixture[0], fixture[1].with_name("after.json"), *fixture[2:])
    after = _run(next_fixture)
    assert [row["children_sha256"] for row in before["builds"]] == [row["children_sha256"] for row in after["builds"]]
    for left, right in zip(before["cases"], after["cases"], strict=True):
        assert left["question_sha256"] == right["question_sha256"]
        for arm in evaluator.ARMS:
            assert left["arms"][arm]["candidate_ranking_sha256"] == right["arms"][arm]["candidate_ranking_sha256"]


@pytest.mark.parametrize("damage", ["incomplete_dev", "wrong_winner", "changed_source", "unfinished_test",
                                   "test_group_leak", "wrong_family", "test_family_changed"])
def test_rejects_invalid_selection_before_qa_read(fixture, monkeypatch, damage):
    path = fixture[2]
    selection = json.loads(path.read_text())
    if damage == "incomplete_dev":
        dev_path = Path(selection["dev_report_path"])
        dev = json.loads(dev_path.read_text())
        dev["meetings"][0]["arms"].pop("balanced")
        _write_json(dev_path, dev)
        selection["dev_report_sha256"] = file_hash(dev_path)
    elif damage == "wrong_winner":
        selection["winner"] = "compact"
    elif damage == "changed_source":
        selection["source_code_sha256"]["semantic_chunking.py"] = "changed"
    elif damage == "unfinished_test":
        selection["test_evaluation_started_at"] = None
    elif damage == "wrong_family":
        selection["configuration_family"] = "unregistered"
    else:
        test_path = Path(selection["test_report_path"])
        test = json.loads(test_path.read_text())
        if damage == "test_family_changed":
            test["configuration_family"] = "refined"
        else:
            test["meetings"][0]["group_id"] = "boundary-dev"
        _write_json(test_path, test)
    _write_json(path, selection)
    def forbidden(*args):
        raise AssertionError("QA was opened before boundary selection validation.")
    monkeypatch.setattr(evaluator, "_load_dataset", forbidden)
    with pytest.raises(EvaluationProtocolError):
        _run(fixture)
    assert not fixture[1].exists()
    assert fixture[-1].calls == []


def test_rejects_overwrite_without_touching_existing_report(fixture):
    fixture[1].write_text("old report")
    with pytest.raises(EvaluationProtocolError, match="overwrite"):
        _run(fixture)
    assert fixture[1].read_text() == "old report"
    assert fixture[-1].calls == []


def test_retrieval_protocol_failure_is_visible_without_fallback(fixture):
    fixture[-1].tamper = lambda trace: {**trace, "temporal_intent": True}
    report = _run(fixture)
    assert report["status"] == "completed_with_errors"
    assert all(result["error_class"] == "EvaluationProtocolError"
               for row in report["cases"] for result in row["arms"].values())
    assert report["paired_comparisons"]["child_index_context"]["case_count"] == 0


def test_embedding_identity_mismatch_fails_and_checkpoints(fixture):
    fixture[-1]._embedder.info = lambda: {"fingerprint": "different"}
    with pytest.raises(EvaluationProtocolError, match="identity"):
        _run(fixture)
    report = json.loads(fixture[1].read_text())
    assert report["status"] == "failed"
    assert report["cases"] == []
    assert fixture[-1].index.builds == []


def test_parent_reachability_differentiates_fusion_from_packing():
    transcript = "Alice: budget approved.\nBob: funding confirmed.\nCarol: delivery Friday.\n"
    hierarchy = build_hierarchy("scope", transcript,
        config=ChunkingConfig(child_strategy="turn", parent_strategy="flat"))
    # Treat independent turn source intervals as canonical parents.
    hierarchy = ChunkHierarchy(children=hierarchy.children, parents=hierarchy.parents,
        transcript=transcript, config=ChunkingConfig(parent_strategy="topic"), diagnostics={})
    children = hierarchy.children
    quote = "funding confirmed"
    start = transcript.index(quote)
    case = {"expected": {"type": "answer", "gold_spans": [{"char_start": start,
                          "char_end": start + len(quote), "quote": quote}]}}
    trace = {"query_routes": [{"bm25_ids": [c.chunk_id for c in children], "dense_ids": []}]}
    packing = evaluator._reachability(case, hierarchy, children, trace, children[:1])
    fusion = evaluator._reachability(case, hierarchy, children[:1], trace, children[:1])
    recall = evaluator._reachability(case, hierarchy, children[:1],
        {"query_routes": [{"bm25_ids": [children[0].chunk_id], "dense_ids": []}]}, children[:1])
    assert packing["failure_layer"] == "parent_packing"
    assert fusion["failure_layer"] == "fusion_truncation"
    assert recall["failure_layer"] == "route_recall"
    assert fusion["reachable_parent_all_evidence"] is False
    assert fusion["route_union_parent_all_evidence"] is True
