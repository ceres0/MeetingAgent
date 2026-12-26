"""Stage 2 causal controls, source scope and report provenance."""

import json

import pytest
from test_retrieval_iteration import FixtureEmbedder, FixtureIndex
from test_retrieval_iteration import fixture as make_fixture

from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.retrieval_pipeline_evaluation import PROFILE_CONFIGS, evaluate_pipeline_round


@pytest.fixture
def fixture(tmp_path):
    return make_fixture.__wrapped__(tmp_path)


def run(fixture, **kwargs):
    dataset, baseline, output, _ = fixture
    settings = Settings(_env_file=None, data_dir=output.parent / "runtime")
    retriever = kwargs.pop("retriever", RetrievalService(settings, embedder=FixtureEmbedder(), index=FixtureIndex()))
    return evaluate_pipeline_round(dataset, output, settings, baseline_report_path=baseline,
                                    retrieval_service=retriever, packing_policy="coalesced",
                                    progress_callback=lambda _: None, **kwargs)


def test_six_profiles_have_frozen_geometry_packing_and_question_only_plans(fixture):
    report = run(fixture)
    assert report["status"] == "completed"
    assert len(report["cases"]) == 4
    assert report["historical_rank_replay_verified_count"] == 8
    assert len(report["strategies"]) == 12
    assert len(report["comparisons"]) == 14
    assert report["protocol"]["packing_aspects"].startswith("none in every arm")
    assert report["protocol"]["profile_configs"] == PROFILE_CONFIGS
    assert report["planning_completed_before_retrieval_at"]
    assert len(report["negative_cases"]) == 2
    for row in report["cases"]:
        assert row["planning"]["diagnostics"]["actual_backend"] == "deterministic"
        for result in row["arms"].values():
            assert result["status"] == "ok"
            assert result["context_chars"] <= 6000
            assert result["candidate_count"] <= 20
            assert result["pool_candidate_count"] <= 80
        for hierarchy in ("semantic_topic", "semantic_topic_overlap"):
            left = row["arms"][f"{hierarchy}/queries_wider"]["diagnostics"]["pool_candidate_ids"]
            right = row["arms"][f"{hierarchy}/queries_wider_rerank"]["diagnostics"]["pool_candidate_ids"]
            assert left == right
    serialized = fixture[2].read_text()
    for private in ("PRIVATE_SOURCE", "PRIVATE_QUESTION", "PRIVATE_TOPIC", "PRIVATE_FACT", "PRIVATE_TITLE"):
        assert private not in serialized
    with pytest.raises(FileExistsError):
        run(fixture)


def test_backend_fallback_errors_are_visible_without_replacing_the_baseline(fixture):
    settings = Settings(_env_file=None, data_dir=fixture[2].parent / "runtime")
    class BrokenService(RetrievalService):
        def retrieve_aspects(self, *args, **kwargs):
            evidence, diagnostics = super().retrieve_aspects(*args, **kwargs)
            diagnostics["fallback"] = True
            return evidence, diagnostics
    report = run(fixture, retriever=BrokenService(settings, embedder=FixtureEmbedder(), index=FixtureIndex()))
    assert report["status"] == "completed_with_errors"
    assert report["historical_rank_replay_verified_count"] == 8
    for result in report["comparisons"].values():
        assert result["passes_regression_acceptance"] is False


def test_holdout_rejects_a_search_grid_before_it_can_read_questions(fixture):
    dataset, _, output, _ = fixture
    settings = Settings(_env_file=None, data_dir=output.parent / "runtime")
    with pytest.raises(ValueError, match="exactly two"):
        evaluate_pipeline_round(dataset, output, settings, phase="holdout")
    assert not output.exists()


def test_frozen_plans_validate_question_hash_and_are_not_rewritten(fixture):
    dataset, _, output, _ = fixture
    data = json.loads(dataset.read_text())
    import hashlib
    plans = {"dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(), "backend": "test-frozen-question-only",
             "cases": [{"case_id": row["case_id"], "question_sha256": hashlib.sha256(row["question"].encode()).hexdigest(),
                        "plan": {"queries": [row["question"]], "aspects": ["PRIVATE_QUESTION"], "rationale": "fixture"}}
                       for row in data["cases"]]}
    path = output.parent / "plans.json"
    path.write_text(json.dumps(plans))
    report = run(fixture, plans_path=path, profiles=("baseline", "queries_wider_rerank"))
    assert report["status"] == "completed"
    assert report["frozen_plans"]["backend"] == "test-frozen-question-only"
    assert all(row["planning"]["query_count"] == 1 for row in report["cases"])


def test_planned_aspects_cannot_change_the_context_packing_objective(fixture, monkeypatch):
    import meeting_agent.retrieval_pipeline_evaluation as evaluator
    original = evaluator.pack_evidence_context
    calls = []

    def guarded(hierarchy, ranks, question, **kwargs):
        calls.append((question, kwargs.get("aspects"), kwargs["policy"], kwargs["temporal"]))
        return original(hierarchy, ranks, question, **kwargs)

    monkeypatch.setattr(evaluator, "pack_evidence_context", guarded)
    report = run(fixture)
    assert report["status"] == "completed"
    assert len(calls) == 4 * 2 * 6
    assert all(aspects is None and policy == "coalesced" and temporal is False
               for _, aspects, policy, temporal in calls)


def test_reranking_must_preserve_the_exact_ordered_candidate_pool(fixture):
    from meeting_agent.hybrid_evaluation import EvaluationProtocolError
    settings = Settings(_env_file=None, data_dir=fixture[2].parent / "runtime")

    class ChangedPoolService(RetrievalService):
        def retrieve_aspects(self, *args, **kwargs):
            evidence, diagnostics = super().retrieve_aspects(*args, **kwargs)
            if self.settings.retrieval_reranking == "coverage":
                diagnostics["pool_candidate_ids"] = list(reversed(diagnostics["pool_candidate_ids"]))
            return evidence, diagnostics

    retriever = ChangedPoolService(settings, embedder=FixtureEmbedder(), index=FixtureIndex())
    with pytest.raises(EvaluationProtocolError, match="retained candidate pool"):
        run(fixture, retriever=retriever)
    assert json.loads(fixture[2].read_text())["status"] == "failed"


def test_parent_guard_can_run_one_frozen_profile_without_changing_children(fixture):
    report = run(fixture, dialogue_guard=True, hierarchy_arms=("semantic_topic",),
                 profiles=("queries_wider_rerank",))
    assert report["status"] == "completed"
    assert report["protocol"]["stage"] == 3
    assert report["protocol"]["boundary_intervention"].startswith("Changing parent boundaries")
    assert all(row["arms"]["semantic_topic/queries_wider_rerank"]["hierarchy_variant"] == "guarded"
               for row in report["cases"])
    for identifier in {row["meeting_id"] for row in report["builds"]}:
        built = [row for row in report["builds"] if row["meeting_id"] == identifier]
        assert len(built) == 2
        assert built[0]["children_sha256"] == built[1]["children_sha256"]
        assert {row["hierarchy_variant"] for row in built} == {"base", "guarded"}


def test_holdout_requires_one_hierarchy_and_a_matching_frozen_audit(fixture):
    dataset, _, output, _ = fixture
    settings = Settings(_env_file=None, data_dir=output.parent / "runtime")
    with pytest.raises(ValueError, match="two actual arms"):
        evaluate_pipeline_round(dataset, output, settings, phase="holdout",
                                profiles=("baseline", "queries_wider_rerank"))
    with pytest.raises(ValueError, match="source-isolation audit"):
        evaluate_pipeline_round(dataset, output, settings, phase="holdout",
                                profiles=("baseline", "queries_wider_rerank"), hierarchy_arms=("semantic_topic",))
    assert not output.exists()


def test_regression_cannot_label_different_packers_as_fusion_only(fixture):
    with pytest.raises(ValueError, match="same packing policy"):
        run(fixture, baseline_packing_policy="parent")
    assert not fixture[2].exists()


def test_pool_is_filter_scoped_and_contains_every_final_candidate(fixture):
    from meeting_agent.chunking import ChunkingConfig, build_hierarchy
    from meeting_agent.hybrid_evaluation import EvaluationProtocolError
    from meeting_agent.retrieval_pipeline_evaluation import _pool_scores
    from meeting_agent.schemas import MeetingInput, RetrievalFilters
    data = json.loads(fixture[0].read_text())
    source, case = data["meetings"][0], data["cases"][0]
    meeting = MeetingInput(title=source["title"], transcript=source["transcript"], segments=source["segments"])
    hierarchy = build_hierarchy(source["meeting_id"], meeting.transcript,
                                config=ChunkingConfig(child_strategy="turn"), segments=meeting.segments)
    first, second = [child.chunk_id for child in hierarchy.children]
    with pytest.raises(EvaluationProtocolError, match="filtered-out"):
        _pool_scores(case, hierarchy, {"candidate_ids": [first], "pool_candidate_ids": [first, second]},
                     RetrievalFilters(speaker="Alice"))
    with pytest.raises(EvaluationProtocolError, match="outside the declared pool"):
        _pool_scores(case, hierarchy, {"candidate_ids": [first], "pool_candidate_ids": [second]})


def test_audited_holdout_keeps_unprotected_baseline_and_selected_geometry_separate(fixture):
    import hashlib
    dataset, _, output, _ = fixture
    data = json.loads(dataset.read_text())
    audit = {"dataset_id": data["dataset_id"], "dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
             "frozen_before_retrieval_results": True, "question_author_read_retrieval_results": False,
             "known_prior_overlap_counts": {"meeting": 0}, "supplemental_selected_overlap_counts": {"group": 0},
             "source_selection": [{key: row[key] for key in ("meeting_id", "group_id", "transcript_sha256")}
                                  for row in data["meetings"]]}
    audit_path = output.parent / "audit.json"
    audit_path.write_text(json.dumps(audit))
    settings = Settings(_env_file=None, data_dir=output.parent / "runtime")
    service = RetrievalService(settings, embedder=FixtureEmbedder(), index=FixtureIndex())
    report = evaluate_pipeline_round(dataset, output, settings, phase="holdout",
        profiles=("baseline", "queries_wider_rerank"), hierarchy_arms=("semantic_topic",),
        packing_policy="coalesced", baseline_packing_policy="parent", dialogue_guard=True,
        holdout_audit_path=audit_path, retrieval_service=service, progress_callback=lambda _: None)
    assert report["status"] == "completed"
    assert len(report["strategies"]) == 2
    assert report["holdout_audit"]["sha256"] == hashlib.sha256(audit_path.read_bytes()).hexdigest()
    assert all("combined pipeline and context packing" in value for value in report["protocol"]["changed_variables"].values())
    for row in report["cases"]:
        assert row["arms"]["semantic_topic/baseline"]["hierarchy_variant"] == "base"
        assert row["arms"]["semantic_topic/queries_wider_rerank"]["hierarchy_variant"] == "guarded"
