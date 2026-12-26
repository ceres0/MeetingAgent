"""Frozen profiles and real service dispatch, using only synthetic source."""

import json
import os
from dataclasses import asdict

import pytest

from meeting_agent.chunk_profiles import resolve_chunking_config
from meeting_agent.chunking import ChunkingConfig, _chunk
from meeting_agent.config import Settings
from meeting_agent.embeddings import EmbeddingError
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.refined_semantic_chunking import (
    REFINED_CHUNKING_VERSION,
    RefinedSemanticChunkingConfig,
)
from meeting_agent.semantic_chunking import SEMANTIC_CHUNKING_VERSION, SemanticChunkingConfig
from meeting_agent.source_topic_chunking import SOURCE_REFINED_VERSION


@pytest.fixture(autouse=True)
def isolate_settings_environment(monkeypatch):
    for name in os.environ:
        if name.startswith("AGENT_"):
            monkeypatch.delenv(name)


class LocalEmbedder:
    def __init__(self, identity="synthetic-model-1", failure=False):
        self.identity = identity
        self.failure = failure
        self.calls = []

    def fingerprint(self):
        return self.identity

    def embed(self, texts):
        self.calls.append(list(texts))
        if self.failure:
            raise EmbeddingError("SYNTHETIC_MODEL_UNAVAILABLE")
        return [[float("budget" in text.lower()), float("ship" in text.lower()), 0.1]
                for text in texts]


def write_profile(tmp_path, *, builder=None, config=None, **metadata):
    profile = tmp_path / "synthetic-selection.json"
    profile.write_text(json.dumps({
        "winner_config": {
            "builder": builder or "meeting_agent.refined_semantic_chunking.build_refined_semantic_hierarchy",
            "config": asdict(config or RefinedSemanticChunkingConfig(semantic_backend="embedding")),
        }, **metadata,
    }), encoding="utf-8")
    return profile


def source_chunks():
    source = "Alice: The budget needs review.\nBob: We ship after the budget is approved.\n"
    return [_chunk("meeting", source, 0, len(source), 0, [], "c")]


@pytest.mark.parametrize("engine,expected", [
    ("v2", ChunkingConfig()), ("v3", SemanticChunkingConfig()),
    ("v31", RefinedSemanticChunkingConfig()),
])
def test_manual_engine_uses_its_own_defaults(engine, expected):
    settings = Settings(_env_file=None, chunking_engine=engine)
    actual = resolve_chunking_config(settings)
    assert type(actual) is type(expected)
    assert actual == expected


def test_frozen_embedding_profile_survives_unset_settings_defaults(tmp_path):
    selected = RefinedSemanticChunkingConfig(
        semantic_backend="embedding", target_parent_chars=2500,
        parent_boundary_penalty=0.42, child_similarity_threshold=0.72,
        transition_weight=0.55,
    )
    settings = Settings(_env_file=None, chunking_profile=write_profile(tmp_path, config=selected))
    assert settings.chunking_backend == "lexical"
    assert settings.semantic_parent_min_chars == 400
    assert resolve_chunking_config(settings) == selected


def test_only_explicit_overrides_modify_a_frozen_profile(tmp_path):
    selected = RefinedSemanticChunkingConfig(semantic_backend="embedding", parent_boundary_penalty=0.42)
    settings = Settings(_env_file=None, chunking_profile=write_profile(tmp_path, config=selected),
                        chunking_backend="lexical", semantic_child_threshold=0.55,
                        semantic_parent_min_chars=400)
    result = asdict(resolve_chunking_config(settings))
    expected = asdict(selected) | {"semantic_backend": "lexical",
                                  "child_similarity_threshold": 0.55, "min_parent_chars": 400}
    assert result == expected


def test_environment_override_counts_as_explicit(tmp_path, monkeypatch):
    profile = write_profile(tmp_path)
    monkeypatch.setenv("AGENT_CHUNKING_BACKEND", "lexical")
    monkeypatch.setenv("AGENT_SEMANTIC_PARENT_TARGET_CHARS", "1700")
    config = resolve_chunking_config(Settings(_env_file=None, chunking_profile=profile))
    assert config.semantic_backend == "lexical"
    assert config.target_parent_chars == 1700
    assert config.min_parent_chars == RefinedSemanticChunkingConfig().min_parent_chars


@pytest.mark.parametrize("builder", [
    "os.system", "subprocess.run", "meeting_agent.semantic_chunking.untrusted_builder",
    "meeting_agent.refined_semantic_chunking.build_refined_semantic_hierarchy.__call__",
])
def test_profiles_reject_builders_outside_the_allowlist(tmp_path, builder):
    with pytest.raises(ValueError, match="Invalid frozen chunking selection profile"):
        Settings(_env_file=None, chunking_profile=write_profile(tmp_path, builder=builder))


@pytest.mark.parametrize("mutation", ["source_assisted", "unknown_parameter", "bad_bounds"])
def test_invalid_profile_fails_during_settings_validation(tmp_path, mutation):
    profile = write_profile(tmp_path)
    record = json.loads(profile.read_text())
    selected = record["winner_config"]
    if mutation == "source_assisted":
        selected["source_assisted"] = True
    elif mutation == "unknown_parameter":
        selected["config"]["untrusted_parameter"] = "ignored would be unsafe"
    else:
        selected["config"]["target_parent_chars"] = 6001
    profile.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="Invalid .*chunking .*profile"):
        Settings(_env_file=None, chunking_profile=profile)


@pytest.mark.parametrize("engine,version", [
    ("v3", SEMANTIC_CHUNKING_VERSION), ("v31", REFINED_CHUNKING_VERSION),
])
def test_service_dispatches_subclass_to_correct_builder(engine, version):
    service = RetrievalService(Settings(_env_file=None, chunking_engine=engine))
    chunks = source_chunks()
    hierarchy = service.prepare_hierarchy("workspace", "meeting", chunks)
    assert hierarchy.diagnostics["version"] == version
    assert all(child.chunking_version == version for child in hierarchy.children)
    assert service.prepare_hierarchy("workspace", "meeting", chunks) is hierarchy


def test_frozen_refined_profile_dispatch_and_model_fingerprint_drift(tmp_path):
    profile = write_profile(tmp_path, embedding_identity={"fingerprint": "synthetic-model-1"})
    embedder = LocalEmbedder()
    service = RetrievalService(Settings(_env_file=None, chunking_profile=profile), embedder=embedder)
    chunks = source_chunks()
    hierarchy = service.prepare_hierarchy("workspace", "meeting", chunks)
    assert hierarchy.diagnostics["version"] == REFINED_CHUNKING_VERSION
    assert hierarchy.diagnostics["semantic_backend"] == "embedding"
    calls = len(embedder.calls)
    embedder.identity = "synthetic-model-2"
    with pytest.raises(EmbeddingError, match="CHUNKING_PROFILE_MODEL_CHANGED"):
        service.prepare_hierarchy("workspace", "meeting", chunks)
    assert len(embedder.calls) == calls


def test_embedding_failure_reports_actual_backend_and_requested_profile(tmp_path):
    service = RetrievalService(
        Settings(_env_file=None, chunking_profile=write_profile(tmp_path),
                 retrieval_mode="hybrid", retrieval_fallback=True),
        embedder=LocalEmbedder(failure=True),
    )
    evidence, trace = service.retrieve("workspace", "meeting", source_chunks(), "ship", [])
    assert evidence
    assert trace["requested_mode"] == "hybrid"
    assert trace["actual_mode"] == "bm25"
    assert trace["fallback"] is True
    assert trace["segmentation_fallback"] is True
    assert trace["requested_chunking_backend"] == "embedding"
    assert trace["chunking"]["semantic_backend"] == "lexical"
    assert trace["chunking"]["version"] == REFINED_CHUNKING_VERSION


def test_disabled_fallback_does_not_mask_embedding_failure():
    service = RetrievalService(Settings(_env_file=None, chunking_engine="v31",
        chunking_backend="embedding", retrieval_fallback=False), embedder=LocalEmbedder(failure=True))
    with pytest.raises(EmbeddingError, match="SYNTHETIC_MODEL_UNAVAILABLE"):
        service.retrieve("workspace", "meeting", source_chunks(), "budget", [])


def test_service_supports_explicit_source_refinement_with_refined_topic_config():
    service = RetrievalService(Settings(_env_file=None, chunking_engine="v31", source_topic_refinement=True))
    hierarchy = service.prepare_hierarchy("workspace", "meeting", source_chunks())
    assert hierarchy.diagnostics["version"] == SOURCE_REFINED_VERSION


@pytest.mark.parametrize("engine,parent", [("v2", "topic"), ("v3", "topic"), ("v31", "window"), ("v31", "flat")])
def test_invalid_source_refinement_combination_is_rejected(engine, parent):
    with pytest.raises(ValueError):
        settings = Settings(_env_file=None, chunking_engine=engine, parent_chunking=parent,
                            source_topic_refinement=True)
        RetrievalService(settings).prepare_hierarchy("workspace", "meeting", source_chunks())


def test_service_scope_validation_runs_before_embedding():
    embedder = LocalEmbedder()
    service = RetrievalService(Settings(_env_file=None, chunking_engine="v31",
                                        chunking_backend="embedding"), embedder=embedder)
    with pytest.raises(ValueError, match="requested scope"):
        service.prepare_hierarchy("workspace", "another-meeting", source_chunks())
    assert embedder.calls == []


@pytest.mark.parametrize("engine,parent", [("v2", "topic"), ("v3", "topic"), ("v31", "window"), ("v31", "flat")])
def test_budget_passages_reject_unsupported_engine_and_return_policy(engine, parent):
    with pytest.raises(ValueError, match="v3.1 topic parents"):
        Settings(_env_file=None, chunking_engine=engine, parent_chunking=parent,
                 budget_parent_passages=True)


def test_budget_passage_flag_preserves_selected_chunking_parameters(tmp_path):
    selected = RefinedSemanticChunkingConfig(semantic_backend="embedding", transition_weight=0.55)
    settings = Settings(_env_file=None, chunking_profile=write_profile(tmp_path, config=selected),
                        budget_parent_passages=True)
    assert settings.budget_parent_passages is True
    assert resolve_chunking_config(settings) == selected


def test_manual_refined_topic_configuration_supports_budget_passages():
    settings = Settings(_env_file=None, chunking_engine="v31", budget_parent_passages=True)
    assert resolve_chunking_config(settings) == RefinedSemanticChunkingConfig()
