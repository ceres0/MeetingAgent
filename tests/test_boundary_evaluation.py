"""Boundary metrics and dev/test protocol tests using no network/model calls."""

from __future__ import annotations

import ast
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from meeting_agent.boundary_evaluation import (
    BASELINE_ID,
    SELECTION_RULE,
    SOURCE_ASSISTED_ID,
    BoundaryArm,
    BoundaryProtocolError,
    ReferenceRegion,
    atomic_edges,
    boundary_scores,
    canonical_hash,
    default_arms,
    dependency_indicators,
    evaluate_meeting,
    evaluate_partition,
    file_hash,
    load_manifest,
    run_boundary_evaluation,
    segmentation_scores,
    select_dev_winner,
)


def test_boundary_matching_is_one_to_one_and_inclusive():
    result = boundary_scores([9, 10, 11], [10], tolerance=1)
    assert result["matched"] == 1
    assert result["precision"] == pytest.approx(1 / 3)
    assert result["recall"] == 1
    assert result["f1"] == .5
    assert boundary_scores([8, 10], [9, 11], 1)["matched"] == 2


@pytest.mark.parametrize(("predicted", "gold", "f1"), [([], [], 1), ([], [1], 0), ([1], [], 0)])
def test_empty_boundary_conventions(predicted, gold, f1):
    assert boundary_scores(predicted, gold)["f1"] == f1


@pytest.mark.parametrize(("predicted", "gold", "tolerance"), [([1, 1], [], 0), ([], [], -1), ([], [], True)])
def test_invalid_boundary_input(predicted, gold, tolerance):
    with pytest.raises(BoundaryProtocolError):
        boundary_scores(predicted, gold, tolerance)


def test_window_metrics_known_disagreement_and_rounding():
    # N=8; reference segment lengths 4+4, k=2, 6 windows. A missing
    # boundary changes the two windows [2,4] and [3,5].
    result = segmentation_scores([], [4], 8)
    assert result == {"window_diff": 2 / 6, "pk": 2 / 6, "window_units": 2, "windows": 6}
    assert segmentation_scores([4], [4], 8)["window_diff"] == 0
    assert segmentation_scores([], [], 5)["window_units"] == 3
    assert segmentation_scores([], [], 1)["windows"] == 0


def test_windowdiff_can_detect_extra_boundaries_when_pk_does_not():
    # Both have at least one boundary within a window, but differing counts.
    result = segmentation_scores([1, 2, 3, 4, 5, 6, 7], [4], 8)
    assert result["window_diff"] > result["pk"]


@pytest.mark.parametrize("boundaries", [[0], [8], [3, 3]])
def test_segmentation_rejects_endpoints_duplicates(boundaries):
    with pytest.raises(BoundaryProtocolError):
        segmentation_scores(boundaries, [4], 8)


def test_purity_fragmentation_and_reference_instance_identity():
    transcript = "aaaa.bbbb.cccc.dddd."
    reference = [ReferenceRegion(0, 10, "topic.1"), ReferenceRegion(10, 20, "topic.2")]
    perfect = evaluate_partition(transcript, [(0, 10), (10, 20)], reference)
    merged = evaluate_partition(transcript, [(0, 20)], reference)
    fragmented = evaluate_partition(transcript, [(0, 5), (5, 10), (10, 20)], reference)
    assert perfect["source_length_weighted_topic_purity"] == 1
    assert perfect["exact"]["f1"] == 1
    assert merged["source_length_weighted_topic_purity"] == .5
    assert merged["fragmentation"]["excess"] == 0
    assert fragmented["source_length_weighted_topic_purity"] == 1
    assert fragmented["fragmentation"]["per_reference_region"] == [2, 1]
    assert fragmented["fragmentation"]["excess"] == 1


def test_purity_is_character_weighted_and_duplicate_label_occurrences_distinct():
    source = "abcdefghij"
    reference = [ReferenceRegion(0, 2, "instance1"), ReferenceRegion(2, 9, "instance2"),
                 ReferenceRegion(9, 10, "instance3")]
    result = evaluate_partition(source, [(0, 10)], reference)
    assert result["source_length_weighted_topic_purity"] == .7
    assert result["mixed_topic_blocks"] == 1


@pytest.mark.parametrize("intervals", [[(0, 3), (4, 8)], [(0, 5), (4, 8)], [(0, 7)], [(1, 8)]])
def test_partition_requires_lossless_nonoverlap(intervals):
    with pytest.raises(BoundaryProtocolError):
        evaluate_partition("abcdefgh", intervals, [ReferenceRegion(0, 8, "source1")])


def test_reference_requires_source_coverage_and_merged_adjacent_identity():
    with pytest.raises(BoundaryProtocolError):
        evaluate_partition("abcd", [(0, 4)], [ReferenceRegion(0, 2, "x")])
    with pytest.raises(BoundaryProtocolError):
        evaluate_partition("abcd", [(0, 4)], [ReferenceRegion(0, 2, "x"), ReferenceRegion(2, 4, "x")])


def test_tolerance_units_are_source_sentences_not_gold_segments():
    text = "One. Two. Three. Four."
    edges = atomic_edges(text)
    assert edges == [0, 5, 10, 17, 22]
    gold = [ReferenceRegion(0, 10, "a"), ReferenceRegion(10, 22, "b")]
    result = evaluate_partition(text, [(0, 17), (17, 22)], gold)
    assert result["exact"]["f1"] == 0
    assert result["tolerant"]["f1"] == 1
    assert result["projection"]["atomic_units"] == 4


def test_dependency_diagnostics_do_not_call_same_speaker_split_wrong():
    text = "Alice: Which option?\nBob: Yes.\nAlice: A separate subject."
    boundary = text.index("Bob")
    result = dependency_indicators(text, [(0, boundary), (boundary, len(text))])
    assert result["question_short_response_links"] == 1
    assert result["question_short_response_links_cut"] == 1
    assert result["sentence_internal_cuts"] == 0
    assert result["continuous_speaker_turn_internal_cuts"] == 0
    assert "Indicators only" in result["interpretation"]


@dataclass(frozen=True)
class FakeConfig:
    cut: int | None = None


class FakeEmbedder:
    def info(self):
        return {"provider": "offline-test-double", "fingerprint": "fake-v1"}


def fake_builder(meeting_id, transcript, *, config, embedder, segments=None):
    if segments is None:
        cut = config.cut
    else:
        cut = segments[1]["char_start"]
    spans = [(0, cut), (cut, len(transcript))] if cut is not None else [(0, len(transcript))]
    chunks = [SimpleNamespace(char_start=a, char_end=b) for a, b in spans]
    return SimpleNamespace(parents=chunks, children=chunks, diagnostics={"fake": True})


def fake_reference(raw_root, meeting_id, transcript, *, topic_level):
    assert topic_level == 0
    rows = [{"char_start": 0, "char_end": 8, "topic_id": "source.a"},
            {"char_start": 8, "char_end": len(transcript), "topic_id": "source.b"}]
    return rows, {"reference_regions": rows, "provenance": "test-fixture-only"}


@pytest.fixture
def benchmark(tmp_path):
    meetings = []
    for split, name in [("dev", "ES2007d"), ("test", "ES2008d")]:
        text = f"A: One. B: Two {name}."
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({"transcript": text}))
        xml = tmp_path / f"{name}.xml"
        xml.write_text("source topic fixture")
        meetings.append({"meeting_id": name, "group_id": name[:-1], "benchmark_split": split,
                         "meeting_path": str(path), "topic_xml_path": str(xml),
                         "transcript_sha256": hashlib.sha256(text.encode()).hexdigest(),
                         "topic_xml_sha256": file_hash(xml)})
    manifest = {"dataset_id": "offline-boundary-test", "frozen_before_candidate_scores": True,
                "selection_objective": SELECTION_RULE, "meetings": meetings,
                "reference_granularity": "source top-level instance", "raw_root": str(tmp_path)}
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    arms = {BASELINE_ID: BoundaryArm(FakeConfig(), fake_builder),
            "good": BoundaryArm(FakeConfig(8), fake_builder),
            "bad": BoundaryArm(FakeConfig(), fake_builder),
            SOURCE_ASSISTED_ID: BoundaryArm(FakeConfig(), fake_builder, True)}
    return path, manifest, arms


def test_inference_cannot_observe_gold_metadata_or_gold_derived_endpoints(benchmark):
    path, manifest, _ = benchmark
    events = []

    def isolated_builder(meeting_id, transcript, **kwargs):
        assert "segments" not in kwargs
        events.append("infer")
        return fake_builder(meeting_id, transcript, **kwargs)

    def source_loader(*args, **kwargs):
        assert events == ["infer"]
        events.append("reference")
        return fake_reference(*args, **kwargs)

    evaluate_meeting(manifest["meetings"][0], path.parent,
                     {"automatic": BoundaryArm(FakeConfig(), isolated_builder)},
                     FakeEmbedder(), source_loader)
    assert events == ["infer", "reference"]


def test_dev_selects_all_configs_and_test_evaluates_only_frozen_winner_once(benchmark, tmp_path):
    path, _, arms = benchmark
    selection = tmp_path / "selection.json"
    dev = run_boundary_evaluation(path, split="dev", output=tmp_path / "dev.json",
                                 selection_path=selection, embedder=FakeEmbedder(),
                                 arms=arms, reference_loader=fake_reference)
    assert set(dev["active_arms"]) == set(arms)
    assert json.loads(selection.read_text())["winner"] == "good"
    test = run_boundary_evaluation(path, split="test", output=tmp_path / "test.json",
                                  selection_path=selection, embedder=FakeEmbedder(),
                                  arms=arms, reference_loader=fake_reference)
    assert test["active_arms"] == [BASELINE_ID, "good", SOURCE_ASSISTED_ID]
    assert {r["benchmark_split"] for r in test["meetings"]} == {"test"}
    assert all("bad" not in r["arms"] for r in test["meetings"])
    with pytest.raises(BoundaryProtocolError, match="already started"):
        run_boundary_evaluation(path, split="test", output=tmp_path / "test-again.json",
                                selection_path=selection, embedder=FakeEmbedder(),
                                arms=arms, reference_loader=fake_reference)


@pytest.mark.parametrize("mutation", ["manifest", "grid", "report", "identity"])
def test_frozen_protocol_rejects_drift(benchmark, tmp_path, mutation):
    path, manifest, arms = benchmark
    selection = tmp_path / "selection.json"
    report = tmp_path / "dev.json"
    run_boundary_evaluation(path, split="dev", output=report, selection_path=selection,
                            embedder=FakeEmbedder(), arms=arms, reference_loader=fake_reference)
    embedder = FakeEmbedder()
    if mutation == "manifest":
        manifest["dataset_id"] = "changed"
        path.write_text(json.dumps(manifest))
    elif mutation == "grid":
        arms["good"] = BoundaryArm(FakeConfig(9), fake_builder)
    elif mutation == "report":
        report.write_text(report.read_text() + "\n")
    else:
        embedder.info = lambda: {"provider": "different-test-double"}
    with pytest.raises(BoundaryProtocolError):
        run_boundary_evaluation(path, split="test", output=tmp_path / "test.json",
                                selection_path=selection, embedder=embedder,
                                arms=arms, reference_loader=fake_reference)


def test_source_assisted_score_never_enters_winner_selection():
    def score(f1):
        return {"parent_macro_tolerant_f1": f1, "parent_macro_window_diff": 0,
                "parent_macro_fragmentation_excess": 0}
    arms = {BASELINE_ID: BoundaryArm(FakeConfig(), fake_builder),
            "candidate": BoundaryArm(FakeConfig(), fake_builder),
            SOURCE_ASSISTED_ID: BoundaryArm(FakeConfig(), fake_builder, True)}
    assert select_dev_winner({BASELINE_ID: score(1), "candidate": score(.1), SOURCE_ASSISTED_ID: score(1)}, arms) == "candidate"


def test_comparison_only_arm_cannot_win_dev_selection():
    arms = {"candidate": BoundaryArm(FakeConfig(), fake_builder),
            "comparison_v3_broad": BoundaryArm(FakeConfig(), fake_builder, selection_eligible=False)}
    summaries = {name: {"parent_macro_tolerant_f1": f1, "parent_macro_window_diff": 0,
                        "parent_macro_fragmentation_excess": 0}
                 for name, f1 in [("candidate", .1), ("comparison_v3_broad", 1)]}
    assert select_dev_winner(summaries, arms) == "candidate"


def test_refinement_keeps_frozen_v3_metric_definitions_exactly():
    root = Path(__file__).parents[1]
    previous = root / "reports/chunking-boundaries-v3/source/src/meeting_agent/boundary_evaluation.py"
    current = root / "src/meeting_agent/boundary_evaluation.py"
    names = {"atomic_edges", "_project", "boundary_scores", "segmentation_scores",
             "evaluate_partition", "dependency_indicators", "_partition", "validate_reference"}

    def definitions(path):
        return {node.name: ast.dump(node, include_attributes=False)
                for node in ast.parse(path.read_text()).body
                if isinstance(node, ast.FunctionDef) and node.name in names}

    assert definitions(previous) == definitions(current)


@pytest.mark.parametrize("mutation", ["question", "series", "hash", "not_frozen"])
def test_manifest_enforces_no_qa_and_series_isolation(benchmark, mutation):
    path, manifest, _ = benchmark
    if mutation == "question":
        manifest["meetings"][0]["question"] = "This must never reach boundary selection"
    elif mutation == "series":
        manifest["meetings"][1]["group_id"] = manifest["meetings"][0]["group_id"]
    elif mutation == "hash":
        manifest["meetings"][1]["transcript_sha256"] = manifest["meetings"][0]["transcript_sha256"]
    else:
        manifest["frozen_before_candidate_scores"] = False
    path.write_text(json.dumps(manifest))
    with pytest.raises(BoundaryProtocolError):
        load_manifest(path)


def test_default_real_grid_is_embedding_and_no_overlap():
    arms = default_arms()
    assert len(arms) == 7
    assert all(arm.config.semantic_backend == "embedding" for arm in arms.values())
    assert arms[BASELINE_ID].config.overlap_turns == 0
    assert sum(arm.source_assisted for arm in arms.values()) == 1


def test_canonical_hash_order_independence():
    assert canonical_hash({"a": 1, "b": 2}) == canonical_hash({"b": 2, "a": 1})


def test_preregistered_real_manifest_series_holdout():
    path = Path(__file__).parents[1] / "data/eval/ami-topic-boundaries-v1.manifest.json"
    manifest = load_manifest(path)
    assert len(manifest["meetings"]) == 6
    assert sum(row["benchmark_split"] == "dev" for row in manifest["meetings"]) == 3
    audit = json.loads(path.with_name("ami-topic-boundaries-v1.selection-audit.json").read_text())
    excluded = set(audit["exclusion_groups"])
    assert all(row["group_id"].split(":")[1] not in excluded for row in manifest["meetings"])
