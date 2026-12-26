"""Exact additive selection, crop legality, scope, and opt-in runtime dispatch."""

import itertools
import os
import random
from dataclasses import replace

import pytest

from meeting_agent.budget_selection import pack_budget_selection
from meeting_agent.chunking import ChunkHierarchy, _chunk
from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig


def source(costs, counts=None):
    counts = counts or [1] * len(costs)
    text = "".join(chr(65 + i) * cost for i, cost in enumerate(costs))
    parents = []
    children = []
    cursor = 0
    for i, (cost, count) in enumerate(zip(costs, counts, strict=True)):
        p = _chunk("m", text, cursor, cursor + cost, i, [], "p")
        parents.append(p)
        edges = [cursor + cost * j // count for j in range(count + 1)]
        for a, b in zip(edges, edges[1:], strict=False):
            c = _chunk("m", text, a, b, len(children), [], "c").model_copy(
                update={"parent_id": p.chunk_id}
            )
            children.append(c)
        cursor += cost
    return ChunkHierarchy(
        children=children,
        parents=parents,
        transcript=text,
        config=RefinedSemanticChunkingConfig(),
        diagnostics={},
    )


def candidates(h):
    return [
        {"chunk_id": c.chunk_id, "rank": i + 1, "score": 1 / (i + 1)}
        for i, c in enumerate(h.children)
    ]


def test_global_selection_can_skip_expensive_first_hit():
    h = source([100, 45, 45])
    rows = candidates(h)
    selected, trace = pack_budget_selection(h, rows, "?", top_k=2, max_chars=90)
    assert [c.char_start for c in selected] == [100, 145]
    assert trace["initial_candidate_ranks"] == rows
    assert trace["context_chars"] == 90


@pytest.mark.parametrize("seed", range(10))
def test_whole_parent_dp_matches_exhaustive_small_subsets(seed):
    rng = random.Random(seed)
    h = source([rng.randint(5, 18) for _ in range(6)], [rng.randint(1, 2) for _ in range(6)])
    rows = candidates(h)
    rng.shuffle(rows)
    _, trace = pack_budget_selection(h, rows, "?", top_k=3, max_chars=30)
    weights = {r["chunk_id"]: 1_000_000 // (61 + i) for i, r in enumerate(rows)}
    groups = [
        sum(weights[c.chunk_id] for c in h.children if c.parent_id == p.chunk_id) for p in h.parents
    ]
    best = 0
    for count in range(4):
        for ids in itertools.combinations(range(6), count):
            if sum(len(h.parents[i].text) for i in ids) <= 30:
                best = max(best, sum(groups[i] for i in ids))
    assert trace["selection_utility"] == best


def test_crop_is_original_packer_crop_and_never_rewrites_source():
    h = source([70, 60], [2, 3])
    rows = candidates(h)
    a, whole = pack_budget_selection(h, rows, "B", top_k=2, max_chars=100)
    b, crop = pack_budget_selection(h, rows, "B", policy="budget_crop", top_k=2, max_chars=100)
    assert crop["selection_utility"] >= whole["selection_utility"]
    assert len("".join(c.text for c in b)) <= 100
    reference, _ = pack_parent_context(
        h, crop["selected_anchor_order"], "B", top_k=2, max_chars=100
    )
    assert b == reference
    assert all(c.text == h.transcript[c.char_start : c.char_end] for c in b)
    assert rows == candidates(h)


def test_duplicate_candidate_does_not_add_utility():
    h = source([20, 20])
    rows = candidates(h)
    result, trace = pack_budget_selection(h, rows, "?")
    repeated, again = pack_budget_selection(h, [rows[0], rows[0], rows[1]], "?")
    assert result == repeated
    assert trace["selection_utility"] == again["selection_utility"]


def test_empty_candidates_and_budget_too_small():
    h = source([20])
    assert not pack_budget_selection(h, [], "?")[0]
    assert not pack_budget_selection(h, candidates(h), "?", max_chars=1)[0]


@pytest.mark.parametrize(
    "kwargs", [{"top_k": 0}, {"max_chars": 0}, {"max_chars": 1.1}, {"policy": "unknown"}]
)
def test_invalid_parameters(kwargs):
    h = source([10])
    with pytest.raises(ValueError):
        pack_budget_selection(h, candidates(h), "?", **kwargs)


def test_cross_meeting_and_stale_source_rejected():
    h = source([20, 20])
    rows = candidates(h)
    with pytest.raises(ValueError):
        pack_budget_selection(h, [rows[0] | {"meeting_id": "other"}], "?")
    with pytest.raises(ValueError):
        pack_budget_selection(h, [{"chunk_id": "missing"}], "?")
    bad = h.children[0].model_copy(update={"text": "fabricated"})
    with pytest.raises(ValueError):
        pack_budget_selection(replace(h, children=[bad, *h.children[1:]]), rows, "?")


def test_runtime_dispatch_and_restore_parent(monkeypatch):
    for name in os.environ:
        if name.startswith("AGENT_"):
            monkeypatch.delenv(name)
    h = source([1200, 1100, 1200, 1300, 1400, 1400])
    rows = candidates(h)
    for policy in ("budget_whole", "budget_crop"):
        s = Settings(
            _env_file=None,
            chunking_engine="v31",
            budget_parent_passages=True,
            context_packing=policy,
        )
        actual = RetrievalService(s)._pack(h, rows, "?", top_k=6, max_chars=6000)
        assert actual == pack_budget_selection(h, rows, "?", policy=policy)
    baseline = Settings(
        _env_file=None, chunking_engine="v31", budget_parent_passages=True, context_packing="parent"
    )
    assert RetrievalService(baseline)._pack(
        h, rows, "?", top_k=6, max_chars=6000
    ) == pack_parent_context(h, rows, "?")
    with pytest.raises(ValueError):
        Settings(_env_file=None, context_packing="budget_crop")
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            chunking_engine="v31",
            budget_parent_passages=True,
            context_packing="budget_crop",
            dependency_protect_cut=True,
        )


def test_cli_packing_override_preserves_frozen_profile_defaults(tmp_path, monkeypatch):
    import json
    from dataclasses import asdict

    from typer.testing import CliRunner

    from meeting_agent import cli
    from meeting_agent.chunk_profiles import resolve_chunking_config

    for name in os.environ:
        if name.startswith("AGENT_"):
            monkeypatch.delenv(name)
    config = RefinedSemanticChunkingConfig(
        semantic_backend="embedding",
        min_parent_chars=120,
        target_parent_chars=3000,
        transition_weight=0.55,
    )
    profile = tmp_path / "selection.json"
    profile.write_text(
        json.dumps(
            {
                "winner_config": {
                    "builder": "meeting_agent.refined_semantic_chunking.build_refined_semantic_hierarchy",
                    "config": asdict(config),
                }
            }
        )
    )
    monkeypatch.setenv("AGENT_CHUNKING_PROFILE", str(profile))
    monkeypatch.setenv("AGENT_BUDGET_PARENT_PASSAGES", "true")
    monkeypatch.chdir(tmp_path)
    captured = []

    class StopBeforeRetrieval(Exception):
        pass

    def capture(settings):
        captured.append(settings)
        raise StopBeforeRetrieval()

    monkeypatch.setattr(cli, "RetrievalService", capture)
    result = CliRunner().invoke(
        cli.app,
        [
            "retrieve-evidence",
            "m",
            "question",
            "--packing",
            "budget_crop",
            "--data-dir",
            str(tmp_path / "runtime"),
        ],
    )
    assert isinstance(result.exception, StopBeforeRetrieval)
    assert captured[0].context_packing == "budget_crop"
    assert resolve_chunking_config(captured[0]) == config
