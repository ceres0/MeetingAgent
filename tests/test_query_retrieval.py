"""Question planning and candidate selection without benchmark answer inputs."""

import json
from dataclasses import replace

import pytest

from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.query_retrieval import plan_retrieval, rerank_candidates
from meeting_agent.schemas import Plan


def hierarchy_for(transcript):
    return build_hierarchy("m", transcript,
                           config=ChunkingConfig(child_strategy="turn", parent_strategy="topic"))


def rows_for(hierarchy, speakers):
    return [{"chunk_id": next(child.chunk_id for child in hierarchy.children if child.speaker == speaker)}
            for speaker in speakers]


def route(question, rows, *, source="original", dense=None):
    return {"query": question, "source": source, "bm25": rows, "dense": dense or []}


@pytest.mark.parametrize("question", [None, "", " \n ", "???"])
def test_planning_requires_a_meaningful_question(question):
    with pytest.raises(ValueError, match="question"):
        plan_retrieval(question)


def test_offline_plan_splits_explicit_questions_without_inventing_details():
    question = "Who owns release delivery; when is the release due; what are its risks; why was it delayed?"
    plan, diagnostics = plan_retrieval(question)
    assert len(plan.queries) == 3
    assert len(plan.aspects) == 4
    assert "why was it delayed" in plan.queries[-1]
    assert diagnostics["actual_backend"] == "deterministic"
    assert diagnostics["fallback"] is False
    assert diagnostics["fallback_reason"] is None
    assert diagnostics["question_only"]
    assert "Alice" not in " ".join(plan.queries)


def test_chinese_multiple_questions_split_but_noun_lists_remain_whole():
    question = "计划由谁负责，什么时候完成，为什么延期？"
    plan, _ = plan_retrieval(question)
    assert plan.queries == ["计划由谁负责", "什么时候完成", "为什么延期"]
    question = "What are shipping, component, and labor costs?"
    plan, _ = plan_retrieval(question)
    assert plan.queries == [question[:-1]]


def test_ambiguous_reference_is_preserved_without_guessing_its_target():
    plan, _ = plan_retrieval("Who is responsible for that?")
    assert plan.queries == ["Who is responsible for that"]
    assert plan.aspects == ["Who is responsible for that"]


def test_normalization_handles_any_asr_initialism_without_transcript_access():
    plan, _ = plan_retrieval("Who owns the A_P_I_; and why is U_I_ delayed?")
    assert "A_P_I_" not in " ".join(plan.queries)
    assert "API" in " ".join(plan.queries)
    assert "UI" in " ".join(plan.queries)


def test_existing_model_adapter_gets_only_question_and_mode():
    class Planner:
        def __init__(self):
            self.calls = []

        def complete(self, stage, payload):
            self.calls.append((stage, payload))
            return ({"queries": ["release owner", "RELEASE OWNER?", "release deadline"],
                     "aspects": ["owner", "deadline"], "rationale": "Locate responsibility and timing."},
                    {"provider": "test", "input_tokens": 12, "api_key": "never disclose"})

    planner = Planner()
    plan, diagnostics = plan_retrieval("Who owns the release and when is it due?", planner=planner)
    assert planner.calls == [("plan", {"question": "Who owns the release and when is it due?", "mode": "qa"})]
    assert plan.queries == ["release owner", "release deadline"]
    assert diagnostics["actual_backend"] == "model"
    assert diagnostics["fallback"] is False
    assert diagnostics["duplicate_query_count"] == 1
    assert diagnostics["usage"] == {"provider": "test", "input_tokens": 12}
    assert "never disclose" not in json.dumps(diagnostics)


def test_callable_model_can_return_plan_directly():
    expected = Plan(queries=["delivery owner"], aspects=["owner"], rationale="Find ownership.")
    plan, diagnostics = plan_retrieval("Who owns delivery?", planner=lambda question: expected)
    assert plan == expected
    assert not diagnostics["fallback"]


@pytest.mark.parametrize("planner", [lambda question: {"wrong": "schema"},
                                     lambda question: {"queries": ["owner"]}])
def test_invalid_model_plan_falls_back_explicitly(planner):
    plan, diagnostics = plan_retrieval("Who owns delivery?", planner=planner)
    assert plan.queries == ["Who owns delivery"]
    assert diagnostics["fallback_reason"] == "planner_failed_or_invalid"
    assert diagnostics["error_type"] == "ValidationError"


def test_model_failure_records_error_type_without_exception_body():
    def unavailable(question):
        raise RuntimeError("credential-secret private server response")

    _, diagnostics = plan_retrieval("Who owns delivery?", planner=unavailable)
    assert diagnostics["error_type"] == "RuntimeError"
    assert "credential-secret" not in json.dumps(diagnostics)


def test_long_question_bounding_is_reported_and_satisfies_plan_contract():
    plan, diagnostics = plan_retrieval("What constraints apply to " + "deployment " * 60)
    assert len(plan.queries[0]) <= 300
    assert len(plan.aspects[0]) <= 160
    assert diagnostics["query_truncation_count"] == 1
    assert diagnostics["aspect_truncation_count"] == 1


def test_unique_planned_queries_collectively_equal_original_vote():
    hierarchy = hierarchy_for("Topic: delivery\nA: Alice owns delivery.\nTopic: snacks\nB: Tea coffee juice.\n")
    original, distractor = rows_for(hierarchy, ["A"]), rows_for(hierarchy, ["B"])
    routes = [route("delivery owner", original), route("tea", distractor, source="aspect"),
              route("coffee", distractor, source="aspect"), route("juice", distractor, source="aspect")]
    candidates, diagnostics = rerank_candidates(hierarchy, "delivery owner", [], routes, strategy="rrf")
    assert candidates[0]["chunk_id"] == original[0]["chunk_id"]
    weights = diagnostics["query_routes"]
    assert weights[0]["rrf_weight"] == 1
    assert sum(item["rrf_weight"] for item in weights[1:]) == 1
    assert candidates[0]["score"] == pytest.approx(candidates[1]["score"])


def test_duplicate_query_spellings_or_duplicate_hits_cannot_multiply_votes():
    hierarchy = hierarchy_for("Topic: delivery\nA: Release owner.\nB: Release deadline.\n")
    original, planned = rows_for(hierarchy, ["A", "B"]), rows_for(hierarchy, ["B", "A"])
    routes = [route("release owner?", original), route("release deadline", planned, source="aspect")]
    first = rerank_candidates(hierarchy, "release owner?", ["owner", "deadline"], routes)
    repeated = [*routes, route("RELEASE DEADLINE?", planned * 2, source="aspect"),
                route("release owner", original, source="aspect")]
    assert first == rerank_candidates(hierarchy, "release owner?", ["owner", "deadline"], repeated)


def test_query_vote_is_shared_between_modalities_instead_of_double_counted():
    hierarchy = hierarchy_for("A: The release owner.\n")
    rows = rows_for(hierarchy, ["A"])
    single, _ = rerank_candidates(hierarchy, "release owner", [], [route("release owner", rows)])
    hybrid, _ = rerank_candidates(hierarchy, "release owner", [], [route("release owner", rows, dense=rows)])
    assert single[0]["score"] == hybrid[0]["score"]


def test_diversity_moves_another_relevant_parent_ahead_of_repeated_parent_hits():
    hierarchy = hierarchy_for("Topic: budget\nA: Release cost estimate.\nB: Release cost details.\n"
                              "C: Release cost discussion.\nTopic: date\nD: Release date is Tuesday.\n")
    routes = [route("release cost and date", rows_for(hierarchy, ["A", "B", "C", "D"]))]
    baseline, first = rerank_candidates(hierarchy, "release cost and date", ["release cost", "release date"],
                                        routes, strategy="rrf", limit=2)
    improved, second = rerank_candidates(hierarchy, "release cost and date", ["release cost", "release date"],
                                         routes, strategy="coverage", limit=2)
    assert baseline[0]["chunk_id"] == improved[0]["chunk_id"]
    assert baseline[1]["chunk_id"] == rows_for(hierarchy, ["B"])[0]["chunk_id"]
    assert improved[1]["chunk_id"] == rows_for(hierarchy, ["D"])[0]["chunk_id"]
    assert first["pool_candidate_ids"] == second["pool_candidate_ids"]
    assert second["selected_parent_count"] == 2


def test_diversity_does_not_promote_weak_distractor_ahead_of_strong_repeated_hits():
    hierarchy = hierarchy_for("Topic: delivery\nA: Release risk.\nB: Release risk mitigation.\n"
                              "Topic: unrelated\nC: Lunch menu.\n")
    original = rows_for(hierarchy, ["A", "B"])
    routes = [route("release risk", original, dense=original),
              route("risk mitigation", original, source="aspect"),
              route("lunch", rows_for(hierarchy, ["C"]), source="aspect")]
    selected, _ = rerank_candidates(hierarchy, "release risk", ["risk", "mitigation"], routes, limit=2)
    assert {item["chunk_id"] for item in selected} == {item["chunk_id"] for item in original}


def test_aspect_route_provenance_can_support_nonliteral_candidate_relevance():
    hierarchy = hierarchy_for("A: Components are inexpensive.\nB: It ships on Tuesday.\n")
    routes = [route("delivery timing", rows_for(hierarchy, ["A", "B"])),
              route("delivery timing", rows_for(hierarchy, ["B"]), source="aspect"),
              route("shipping deadline", [], source="aspect", dense=rows_for(hierarchy, ["B"]))]
    selected, diagnostics = rerank_candidates(hierarchy, "delivery timing", ["shipping deadline"], routes)
    hit = next(item for item in selected if item["chunk_id"] == rows_for(hierarchy, ["B"])[0]["chunk_id"])
    assert hit["aspect_ids"] == [0]
    assert any(item["backend"] == "dense" and item["source"] == "aspect" for item in hit["query_provenance"])
    assert "unverified" in diagnostics["support_method"]


def test_broad_pool_is_independent_of_final_ranking_limit():
    hierarchy = hierarchy_for("A: owner.\nB: timing.\nC: cost.\n")
    routes = [route("owner timing cost", rows_for(hierarchy, ["A", "B", "C"]))]
    selected, diagnostics = rerank_candidates(hierarchy, "owner timing cost", [], routes, limit=1, pool_limit=3)
    assert len(selected) == 1
    assert len(diagnostics["pool_candidate_ids"]) == 3
    assert diagnostics["raw_unique_candidate_count"] == 3


def test_ties_are_deterministic_even_when_backend_order_swaps():
    hierarchy = hierarchy_for("A: release.\nB: release.\n")
    first = rows_for(hierarchy, ["A", "B"])
    second = list(reversed(first))
    left, _ = rerank_candidates(hierarchy, "release", [], [route("release", first, dense=second)])
    right, _ = rerank_candidates(hierarchy, "release", [], [route("release", second, dense=first)])
    assert [row["chunk_id"] for row in left] == [row["chunk_id"] for row in right]
    assert left[0]["chunk_id"] == first[0]["chunk_id"]


def test_candidate_diagnostics_drop_untrusted_row_fields():
    hierarchy = hierarchy_for("A: release owner.\n")
    rows = [{**rows_for(hierarchy, ["A"])[0], "api_key": "secret", "score": float("nan"),
             "rank": -100, "gold_quote": "forbidden benchmark content"}]
    selected, diagnostics = rerank_candidates(hierarchy, "release owner", [], [route("release owner", rows)])
    assert selected[0]["rank"] == 1
    encoded = json.dumps(diagnostics, allow_nan=False)
    assert "secret" not in encoded
    assert "forbidden benchmark content" not in encoded


@pytest.mark.parametrize("mutation", ["unknown_id", "foreign_meeting", "duplicate_id", "altered_source"])
def test_foreign_or_ambiguous_source_identity_fails_closed(mutation):
    hierarchy = hierarchy_for("A: release owner.\n")
    rows = rows_for(hierarchy, ["A"])
    if mutation == "unknown_id":
        rows[0]["chunk_id"] = "foreign-child"
    elif mutation == "foreign_meeting":
        rows[0]["meeting_id"] = "another-meeting"
    elif mutation == "duplicate_id":
        hierarchy = replace(hierarchy, children=[*hierarchy.children, hierarchy.children[0]])
    else:
        hierarchy = replace(hierarchy, children=[hierarchy.children[0].model_copy(update={"text": "fake"})])
    with pytest.raises(ValueError):
        rerank_candidates(hierarchy, "release owner", [], [route("release owner", rows)])


def test_source_scope_is_validated_across_parents_and_children():
    hierarchy = hierarchy_for("A: release owner.\n")
    hierarchy = replace(hierarchy, parents=[hierarchy.parents[0].model_copy(update={"meeting_id": "other"})])
    with pytest.raises(ValueError, match="scoped meeting"):
        rerank_candidates(hierarchy, "release", [], [])


@pytest.mark.parametrize("routes", [[route("different question", [], source="original")],
                                     [route("rewritten query", [], source="aspect")]])
def test_routes_cannot_replace_or_omit_the_original_question(routes):
    hierarchy = hierarchy_for("A: release owner.\n")
    with pytest.raises(ValueError, match="original"):
        rerank_candidates(hierarchy, "release owner", [], routes)


def test_empty_candidates_return_empty_result_without_fabricating_evidence():
    hierarchy = hierarchy_for("A: release owner.\n")
    selected, diagnostics = rerank_candidates(hierarchy, "lunar transport", [], [route("lunar transport", [])])
    assert selected == []
    assert diagnostics["raw_unique_candidate_count"] == 0
    assert diagnostics["candidate_ids"] == []


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": 3, "pool_limit": 2},
                                    {"pool_limit": True}, {"strategy": "cross_encoder"}])
def test_invalid_limits_or_unimplemented_reranker_fail_explicitly(kwargs):
    with pytest.raises(ValueError):
        rerank_candidates(hierarchy_for("A: release.\n"), "release", [], [], **kwargs)


def test_safety_split_child_preserves_all_parent_provenance():
    transcript = "A: " + "release constraints " * 10 + ".\n"
    hierarchy = build_hierarchy("m", transcript, config=ChunkingConfig(
        child_strategy="turn", max_child_chars=1000, max_parent_chars=50))
    selected, _ = rerank_candidates(hierarchy, "release constraints", [],
                                    [route("release constraints", rows_for(hierarchy, ["A"]))])
    assert selected[0]["parent_ids"] == [parent.chunk_id for parent in hierarchy.parents]
