"""Test the evaluator with tiny artificial labels, without any downloaded corpus."""

import json
from dataclasses import replace

import pytest

from scripts.public_eval.bootstrap import checkout
from scripts.public_eval.model_report import classify
from scripts.public_eval.score import build, highlight_alignment, overlap, ref_scores
from scripts.public_eval.sources import Probe, Record
from scripts.public_eval.summarize import changes, compare


def test_answers_headlines_and_labels_are_not_part_of_application_input():
    r = Record(
        "vcsum",
        "dev",
        "never-show-title",
        "group",
        [
            ("First", ""),
            ("Guest", "早上好。"),
            ("Guest", "运输路线已经确定，主要讨论冷链仓储。" * 70),
        ],
        queries=[Probe("never-show-query", ((2, 2),), "never-show-reference")],
        summary="never-show-summary",
    )
    doc, mapping = build(r)
    assert "never-show" not in json.dumps(doc)
    assert list(mapping.values())[0] == 1 and set(list(mapping.values())[1:]) == {2}
    assert len(mapping) >= 3
    assert ref_scores([2, 2], ((1, 1), (2, 2)))["span5"] == 0.5
    assert ref_scores([], ((1, 1),))["no_refs"] == 1
    assert ref_scores([1, 1, 1, 1, 1, 2], ((2, 2),))["hit5"] == 0
    assert replace(r, summary="another").payload() == r.payload()


def test_exact_highlight_alignment_and_capped_multiset_overlap():
    r = Record("vcsum", "train", "x", "g", [(None, "海风很大。")], highlights=[[1, 1, 0, 0, 0]])
    d, m = build(r)
    assert highlight_alignment([{"text": "海风很…", "refs": ["t1"]}], r, d, m) == {
        "chars": 3,
        "highlighted": 2,
    }
    assert highlight_alignment([{"text": "风浪", "refs": ["t1"]}], r, d, m)["chars"] == 0
    assert overlap("one two one two", "one two", False) == 0.5
    assert overlap("讨论", "讨论", True) == 1


def test_comparison_preserves_group_sizes_and_checks_ids():
    group = {"one": [1.0] * 5, "two": [-1.0], "three": [0.0, 0.0]}
    report = changes(group)
    assert report["delta"] == 0.5 and report["groups"] == 3
    assert report["percentile_95"] == changes(group)["percentile_95"]
    assert "percentile_95" not in changes({"one": [0.0]})
    row = {
        "id": "a",
        "sha": "x",
        "group": "g",
        "queries": 0,
        "chars": 3,
        "turns": 1,
        "qa": [],
        "summary_f1": 0,
    }
    assert compare([row], [row])["summary_f1"]["tied"] == 1
    with pytest.raises(ValueError, match="unpaired"):
        compare([row], [{**row, "sha": "other"}])
    with pytest.raises(ValueError, match="duplicate"):
        compare([row, row], [row, row])


def test_range_membership_is_not_semantic_qa_and_rejections_are_counted():
    key = {"source_positions": [100, 200, 201], "spans": [[100, 105]]}
    assert classify({"items": [{"refs": ["t1", "t2"]}]}, key) == "mixed"
    assert classify({"items": [{"refs": ["t1"]}]}, key) == "all_in_range"
    assert classify({"items": []}, key) == "abstain"
    assert classify({"error": "invalid_response", "items": []}, key) == "error"


def test_offline_bootstrap_cannot_replace_an_existing_input(tmp_path):
    path = tmp_path / "sample"
    with pytest.raises(FileNotFoundError):
        checkout(None, "https://example.invalid", path, "0" * 64, 1000)
    path.write_text("retained")
    with pytest.raises(ValueError):
        checkout(None, "https://example.invalid", path, "0" * 64, 1000)
    assert path.read_text() == "retained"
