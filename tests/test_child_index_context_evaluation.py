"""Reject confounded child-context experiments before expensive local evaluation."""

import importlib.util
from dataclasses import replace
from pathlib import Path

import pytest

from meeting_agent.chunk_context import enrich_child_context
from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import EvaluationProtocolError

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/evaluate_child_index_context.py"
_SPEC = importlib.util.spec_from_file_location("child_index_context_evaluation", _SCRIPT)
runner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(runner)


@pytest.fixture
def hierarchy_pair():
    plain = build_hierarchy("meeting", "Alice: Which option lasts two days?\nBob: This battery does.\n",
                            config=ChunkingConfig(child_strategy="turn", semantic_backend="lexical",
                                                  similarity_threshold=-1))
    enriched, diagnostics = enrich_child_context(plain, max_context_chars=400)
    assert diagnostics["enriched_children"] > 0
    return plain, enriched


def test_only_search_representation_is_allowed_to_change(hierarchy_pair):
    plain, enriched = hierarchy_pair
    control = runner.assert_source_geometry(plain, enriched)
    assert control["identical_source_geometry"] is True
    assert plain.children[1].search_text is None
    assert enriched.children[1].search_text is not None
    assert runner._children_hash(plain.children) != runner._children_hash(enriched.children)


@pytest.mark.parametrize("field,value", [
    ("speaker", "Wrong person"), ("topic", "Different topic"),
    ("parent_id", "Different parent"), ("char_start", 999), ("text", "Different source"),
])
def test_child_metadata_mapping_and_geometry_cannot_change(hierarchy_pair, field, value):
    plain, enriched = hierarchy_pair
    altered = replace(enriched, children=[
        enriched.children[0].model_copy(update={field: value}), *enriched.children[1:]])
    with pytest.raises(EvaluationProtocolError, match="changed source geometry"):
        runner.assert_source_geometry(plain, altered)


def test_parent_return_object_cannot_change_even_with_same_children(hierarchy_pair):
    plain, enriched = hierarchy_pair
    altered = replace(enriched, parents=[enriched.parents[0].model_copy(update={"text": "different"})])
    with pytest.raises(EvaluationProtocolError, match="parent return objects"):
        runner.assert_source_geometry(plain, altered)


def test_environment_cannot_enable_planning_reranking_or_larger_context():
    settings = Settings().model_copy(update={"retrieval_pipeline": "aspect", "retrieval_candidates": 100,
        "context_packing": "evidence", "context_temporal": True, "context_use_planned_aspects": True,
        "retrieval_fallback": True, "max_context_chars": 12000,
        "ollama_url": "http://localhost:11434", "qdrant_url": "http://localhost:6333",
        "embedding_model": "bge-m3", "embedding_dimension": 1024})
    fixed = runner.local_settings(settings)
    assert all(getattr(fixed, key) == value for key, value in runner.FIXED_SETTINGS.items())


@pytest.mark.parametrize("updates", [
    {"embedding_model": "other-model"}, {"embedding_dimension": 768},
    {"ollama_url": "https://external.example"}, {"qdrant_url": "http://192.168.1.2:6333"},
])
def test_changed_embedding_or_external_destination_is_rejected(updates):
    settings = Settings().model_copy(update={"ollama_url": "http://localhost:11434",
        "qdrant_url": "http://localhost:6333", "embedding_model": "bge-m3", "embedding_dimension": 1024,
        **updates})
    with pytest.raises(EvaluationProtocolError):
        runner.local_settings(settings)


def test_historical_ranking_and_evidence_are_both_exact_controls():
    previous = {"candidate_ranking_sha256": "old", "evidence": [{"chunk_id": "p1"}],
                "gold_spans": [], "context_all_evidence": True, "context_span_recall": 1,
                "candidate_span_recall_at_20": 1, "context_chars": 100}
    runner.verify_baseline_case(previous, previous)
    for field, value in (("candidate_ranking_sha256", "new"), ("evidence", [{"chunk_id": "p2"}])):
        with pytest.raises(EvaluationProtocolError, match=field):
            runner.verify_baseline_case({**previous, field: value}, previous)


def test_snapshot_guard_rejects_changed_protocol_before_loading_any_data():
    protocol = runner.frozen_protocol()
    protocol["child_context_max_chars"] = 500
    with pytest.raises(EvaluationProtocolError, match="fixed configuration changed"):
        runner.verify_registration({"protocol_version": runner.PROTOCOL, "protocol": protocol},
                                    require_snapshot=False)


def test_snapshot_guard_rejects_source_edits(tmp_path):
    source = tmp_path / "changed.py"
    source.write_text("original")
    registration = {"protocol_version": runner.PROTOCOL, "protocol": runner.frozen_protocol(),
                    "source_root": str(tmp_path), "source_sha256": {"changed.py": runner.file_hash(source)}}
    source.write_text("edited after freeze")
    with pytest.raises(EvaluationProtocolError, match="snapshot changed"):
        runner.verify_registration(registration, require_snapshot=False)
