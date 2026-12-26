"""Source contracts and adversarial local-dependency/return cases."""

from dataclasses import replace

import pytest

from meeting_agent.chunking import ChunkHierarchy, _chunk, _structure
from meeting_agent.dependency_returns import expand_dependency_returns, protect_return_boundaries
from meeting_agent.local_dependencies import extract_dependencies
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig


def hierarchy(text, edge=None, mid="m"):
    segments = _structure(text, [])[1]
    edges = [0] + ([edge] if edge is not None else []) + [len(text)]
    parents = [
        _chunk(mid, text, a, b, i, segments, "p")
        for i, (a, b) in enumerate(zip(edges, edges[1:], strict=False))
    ]
    children = [
        p.model_copy(update={"chunk_id": "c_" + p.chunk_id, "parent_id": p.chunk_id})
        for p in parents
    ]
    return ChunkHierarchy(
        children=children,
        parents=parents,
        transcript=text,
        config=RefinedSemanticChunkingConfig(
            min_parent_chars=1,
            minimum_edge_segment_chars=1,
            target_parent_chars=1000,
            max_parent_chars=1500,
        ),
        diagnostics={"logical_region_spans": [{"char_start": 0, "char_end": len(text)}]},
    )


@pytest.mark.parametrize(
    "source,kind",
    [
        ("Alice: Should we ship tomorrow?\nBob: Yes.\n", "direct_polar_answer"),
        ("Alice: How many days?\nBob: 3 days.\n", "direct_numeric_answer"),
        ("Alice: I propose a red case.\nBob: Agreed.\n", "proposal_confirmation"),
        ("Alice: If approval fails. Then cancel shipment.\n", "condition_consequence"),
        (
            "Alice: We have a proposal for Friday. This proposal needs approval.\n",
            "explicit_nominal_reference",
        ),
        ("Alice: The cost is 12.\nBob: No, 10 not 12.\n", "explicit_numeric_correction"),
        (
            "Alice: Buyers want a fancier remote,\nAlice: which is useful for our design.\n",
            "relative_clause_antecedent",
        ),
        ("甲: 是否明天发货？\n乙: 是的。\n", "direct_polar_answer"),
        ("甲: 如果验收失败。那么取消发货。\n", "condition_consequence"),
    ],
)
def test_positive_rules_have_exact_source_units(source, kind):
    units, links, _ = extract_dependencies("m", source)
    assert any(r.relation_type == kind for r in links)
    for unit in units:
        assert source[unit.start : unit.end]
        assert unit.meeting_id == "m"


@pytest.mark.parametrize(
    "source",
    [
        "Alice: Why blue?\nBob: The battery arrived.\n",
        "Alice: The cost is 12.\nBob: Yes.\n",
        "Alice: Should we ship?\nAlice: Yes.\n",
        "Alice: A proposal or another proposal exists.\nBob: This proposal works.\n",
        "Alice: The cost is 12.\nBob: No, I prefer blue.\n",
        "Alice: If approval fails.\nBob: We bought coffee.\n",
        "Alice: We ordered a case.\nBob: It is ready.\n",
        "Alice: A proposal costs 10.\nBob: A proposal costs 20.\n",
    ],
)
def test_ambiguous_and_same_entity_mentions_do_not_bind(source):
    assert not extract_dependencies("m", source)[1]


def test_explicit_topic_revisit_does_not_bind_across_middle():
    source = (
        "Topic: A\nAlice: Should we ship?\nTopic: B\nBob: Another issue.\nTopic: A\nBob: Yes.\n"
    )
    assert not extract_dependencies("m", source)[1]


def test_b1_repairs_relative_clause_and_preserves_every_character_and_index_child():
    before = "Alice: Buyers will spend more on a fancier remote,\n"
    after = "Alice: which helps our design.\nAlice: Next, we review packaging.\n"
    h = hierarchy(before + after, len(before))
    view, diag = protect_return_boundaries(h, enabled=True)
    assert diag["changed_boundaries"]
    assert "".join(c.text for c in view.parents) == h.transcript
    assert view.children == h.children
    assert all(len(p.text) <= 1500 for p in view.parents)
    assert all(p.text == h.transcript[p.char_start : p.char_end] for p in view.parents)


def test_b1_keeps_macro_edge_and_reports_unclosed():
    before = "Alice: Should we ship?\n"
    after = "Bob: Yes.\n"
    h = hierarchy(before + after, len(before))
    h.diagnostics["logical_region_spans"] = [
        {"char_start": 0, "char_end": len(before)},
        {"char_start": len(before), "char_end": len(h.transcript)},
    ]
    view, diag = protect_return_boundaries(h, enabled=True)
    assert not diag["changed_boundaries"]
    assert diag["unclosed"][0]["reason"] == "immutable_macro_boundary"
    assert [(p.char_start, p.char_end) for p in view.parents] == [
        (p.char_start, p.char_end) for p in h.parents
    ]


def test_off_restores_exact_b0():
    a = "Alice: Should we ship?\n"
    h = hierarchy(a + "Bob: Yes.\n", len(a))
    rows = [{"chunk_id": h.children[-1].chunk_id, "rank": 1, "score": 0.3}]
    assert protect_return_boundaries(h)[0] is h
    assert expand_dependency_returns(h, rows, "Ship?") == pack_parent_context(h, rows, "Ship?")


def test_b2_expansion_marked_and_candidate_ranks_unchanged():
    a = "Alice: Should we ship?\n"
    h = hierarchy(a + "Bob: Yes.\n", len(a))
    rows = [{"chunk_id": h.children[-1].chunk_id, "rank": 1, "score": 0.3}]
    returned, trace = expand_dependency_returns(h, rows, "Ship?", enabled=True)
    assert trace["B2"]["initial_candidate_ranks"] == rows
    assert trace["B2"]["expansion_returned_chars"] == len(a)
    assert "".join(c.text for c in sorted(returned, key=lambda x: x.char_start)) == h.transcript
    assert any(r["source"] == "dependency_expansion" for r in trace["selected"])


def test_budget_rejection_is_deterministic_and_not_semantic_complete():
    a = "Alice: Should we ship?\n"
    h = hierarchy(a + "Bob: Yes.\n", len(a))
    rows = [{"chunk_id": h.children[-1].chunk_id}]
    one = expand_dependency_returns(h, rows, "Ship?", enabled=True, max_chars=5)
    two = expand_dependency_returns(h, rows, "Ship?", enabled=True, max_chars=5)
    assert one == two
    assert len("".join(c.text for c in one[0])) <= 5
    assert not one[1]["B2"]["expansions"][0]["fully_returned"]
    assert one[1]["B2"]["expansions"][0]["status"] == "budget_or_slots_rejected_or_partial"


def test_cycles_duplicate_targets_and_scope_rejections():
    a = "Alice: Should we ship?\n"
    h = hierarchy(a + "Bob: Yes.\n", len(a))
    units, links, _ = extract_dependencies("m", h.transcript)
    link = links[0]
    reverse = replace(
        link, relation_id="cycle", antecedent_id=link.dependent_id, dependent_id=link.antecedent_id
    )
    duplicates = [link, replace(link, relation_id="duplicate"), reverse]
    rows = [{"chunk_id": c.chunk_id} for c in h.children[::-1]]
    returned, trace = expand_dependency_returns(
        h, rows, "Ship?", enabled=True, relations=duplicates
    )
    assert trace["B2"]["max_depth"] == 1
    assert any(x["status"] == "deduplicated" for x in trace["B2"]["expansions"])
    assert sum(len(c.text) for c in returned) <= len(h.transcript)
    for invalid in (
        replace(link, meeting_id="other"),
        replace(link, source_sha256="stale"),
        replace(link, antecedent_id="missing"),
    ):
        _, diag = expand_dependency_returns(h, rows, "Ship?", enabled=True, relations=[invalid])
        assert diag["B2"]["rejected_relations"]
    _, diag = expand_dependency_returns(
        h, rows, "Ship?", enabled=True, allowed_source_spans=[(len(a), len(h.transcript))]
    )
    assert any(x["status"] == "rejected_scope" for x in diag["B2"]["expansions"])


def test_long_source_is_never_dropped_or_enlarged():
    text = "Alice: " + ("long unpunctuated text " * 160) + "\r\n"
    # B0 hard splitting remains authoritative; no invented relation can enlarge it.
    segments = _structure(text, [])[1]
    parents = [
        _chunk("m", text, i, min(i + 1500, len(text)), n, segments, "p")
        for n, i in enumerate(range(0, len(text), 1500))
    ]
    h = hierarchy(text)
    h = replace(
        h,
        parents=parents,
        children=[
            p.model_copy(update={"chunk_id": "c" + p.chunk_id, "parent_id": p.chunk_id})
            for p in parents
        ],
    )
    view, _ = protect_return_boundaries(h, enabled=True)
    assert "".join(p.text for p in view.parents) == text
    assert max(len(p.text) for p in view.parents) <= 1500


def test_tampered_source_rejected():
    h = hierarchy("Alice: Hello.\n")
    h.parents[0] = h.parents[0].model_copy(update={"text": "fabricated"})
    with pytest.raises(ValueError, match="authoritative"):
        protect_return_boundaries(h, enabled=True)


def test_oversize_dependency_is_recorded_not_forced_into_parent():
    before = "Alice: Should we " + ("verify every requirement " * 90) + "?\n"
    text = before + "Bob: Yes.\n"
    segments = _structure(text, [])[1]
    edges = list(range(0, len(before), 1500)) + [len(before), len(text)]
    parents = [
        _chunk("m", text, a, b, i, segments, "p")
        for i, (a, b) in enumerate(zip(edges, edges[1:], strict=False))
    ]
    h = replace(
        hierarchy(text),
        parents=parents,
        children=[
            p.model_copy(update={"chunk_id": "c" + p.chunk_id, "parent_id": p.chunk_id})
            for p in parents
        ],
    )
    _, b1 = protect_return_boundaries(h, enabled=True)
    assert b1["unclosed"]
    _, b2 = expand_dependency_returns(
        h, [{"chunk_id": h.children[-1].chunk_id}], "Ship?", enabled=True
    )
    assert b2["B2"]["expansions"][0]["status"] == "rejected_oversize_unclosed"


def test_runtime_switches_dispatch_without_changing_baseline_candidates(monkeypatch):
    import os

    from meeting_agent.config import Settings
    from meeting_agent.hybrid_retrieval import RetrievalService
    from meeting_agent.schemas import RetrievalFilters

    for key in os.environ:
        if key.startswith("AGENT_"):
            monkeypatch.delenv(key)
    a = "Alice: Should we ship?\n"
    h = hierarchy(a + "Bob: Yes.\n", len(a))
    rows = [{"chunk_id": h.children[-1].chunk_id, "rank": 1, "score": 0.5}]
    expected = pack_parent_context(h, rows, "Ship?")
    s = Settings(_env_file=None, chunking_engine="v31", budget_parent_passages=True)
    assert RetrievalService(s)._pack(h, rows, "Ship?", top_k=6, max_chars=6000) == expected
    b2 = Settings(
        _env_file=None,
        chunking_engine="v31",
        budget_parent_passages=True,
        dependency_return_expansion=True,
    )
    _, trace = RetrievalService(b2)._pack(
        h, rows, "Ship?", top_k=6, max_chars=6000, filters=RetrievalFilters(speaker="Bob")
    )
    assert trace["B2"]["expansions"][0]["status"] == "rejected_scope"
    with pytest.raises(ValueError, match="independently"):
        Settings(
            _env_file=None,
            chunking_engine="v31",
            budget_parent_passages=True,
            dependency_return_expansion=True,
            dependency_protect_cut=True,
        )
    with pytest.raises(ValueError, match="isolated"):
        Settings(_env_file=None, dependency_return_expansion=True)


def test_oracle_scope_and_witness_match_real_packer(monkeypatch):
    import importlib
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    oracle = importlib.import_module("trace_dependency_experiment").oracle
    h = hierarchy("Alice: First.\nBob: Second.\n", len("Alice: First.\n"))
    gold = [{"char_start": p.char_start, "char_end": p.char_end} for p in h.parents]
    rows = [{"chunk_id": c.chunk_id} for c in h.children]
    result = oracle(h, gold, rows, "?")
    assert result["status"] == "feasible"
    returned, _ = pack_parent_context(h, result["candidate_order"], "?")
    assert result["rendered_source_chars"] == len("".join(c.text for c in returned))
    assert oracle(h, gold, rows[:1], "?")["status"] == "infeasible_proven"
    assert oracle(h, [], rows, "?")["status"] == "unknown"


def test_oracle_can_prove_six_slot_limit(monkeypatch):
    import importlib
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    oracle = importlib.import_module("trace_dependency_experiment").oracle
    text = "ABCDEFG"
    h = hierarchy(text)
    parents = [_chunk("m", text, i, i + 1, i, [], "p") for i in range(7)]
    h = replace(
        h,
        parents=parents,
        children=[
            p.model_copy(update={"chunk_id": "c" + p.chunk_id, "parent_id": p.chunk_id})
            for p in parents
        ],
    )
    result = oracle(
        h, [{"char_start": 0, "char_end": 7}], [{"chunk_id": c.chunk_id} for c in h.children], "?"
    )
    assert result["status"] == "infeasible_proven"
    assert result["reason"] == "more_than_six_distinct_required_parents"
