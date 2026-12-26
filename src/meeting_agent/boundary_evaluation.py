"""Question-free, source-annotated boundary evaluation with a frozen dev/test split.

Exact boundaries use original character offsets. Tolerant boundary matching and
WindowDiff/Pk use source-independent sentence/line units, never gold-derived
units. Top-level AMI topic *instances*, including recurring labels, are the
reference. Purity uses character intersection; it is paired with fragmentation
because tiny fragments can otherwise obtain perfect purity.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from meeting_agent.chunking import (
    ChunkingConfig,
    _content,
    _sentence_spans,
    _structure,
    build_hierarchy,
)

PROTOCOL_VERSION = "ami-source-boundaries-dev-select-test-once-v1"
BASELINE_ID = "baseline_v2"
SOURCE_ASSISTED_ID = "source_assisted_v3"
SELECTION_RULE = [
    "max macro parent tolerant F1 (one source-independent atomic unit)",
    "min macro parent WindowDiff",
    "min macro parent fragmentation excess",
    "lexicographic config ID",
]


class BoundaryProtocolError(ValueError):
    """Invalid source coordinates, evaluation input, or dev/test isolation."""


@dataclass(frozen=True)
class ReferenceRegion:
    char_start: int
    char_end: int
    topic_id: str


@dataclass(frozen=True)
class BoundaryArm:
    config: Any
    builder: Callable
    source_assisted: bool = False
    selection_eligible: bool = True


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _partition(intervals: Sequence[tuple[int, int]], length: int, name: str) -> None:
    cursor = 0
    for start, end in intervals:
        if type(start) is not int or type(end) is not int or start != cursor or not start < end <= length:
            raise BoundaryProtocolError(f"{name} must partition the complete source without overlaps/gaps")
        cursor = end
    if cursor != length or not intervals:
        raise BoundaryProtocolError(f"{name} must partition the complete source without overlaps/gaps")


def validate_reference(regions: Sequence[ReferenceRegion], length: int) -> None:
    _partition([(r.char_start, r.char_end) for r in regions], length, "reference")
    if any(not isinstance(r.topic_id, str) or not r.topic_id for r in regions):
        raise BoundaryProtocolError("reference topic IDs must be nonempty source node IDs")
    if any(a.topic_id == b.topic_id for a, b in zip(regions, regions[1:], strict=False)):
        raise BoundaryProtocolError("adjacent reference regions with the same topic ID must be merged")


def atomic_edges(transcript: str) -> list[int]:
    """Sentence punctuation/newline boundaries, including source start/end.

    This tokenizer is frozen independently of both reference labels and v3
    chunker units. A partial sentence is a unit; no embedding or length cap is
    used here. Coordinates include original speaker prefixes and whitespace.
    """
    if not transcript:
        raise BoundaryProtocolError("transcript must not be empty")
    return [0, *(end for _, end in _sentence_spans(transcript, 0, len(transcript)))]


def _project(offset: int, edges: Sequence[int]) -> int:
    """Nearest sentence edge, ties to the earlier edge (0..N inclusive)."""
    upper = bisect.bisect_left(edges, offset)
    if upper == 0:
        return 0
    if upper == len(edges):
        return upper - 1
    return upper - 1 if offset - edges[upper - 1] <= edges[upper] - offset else upper


def boundary_scores(predicted: Sequence[int], reference: Sequence[int], tolerance: int = 0) -> dict:
    """Maximum one-to-one monotone matching within an inclusive distance.

    Sorted greedy matching is maximum-cardinality for equal-radius intervals.
    Duplicates are rejected: collapsing duplicate projected offsets happens
    explicitly in the metric caller. Empty/empty is perfect; a one-sided empty
    set yields F1=0, with precision=1 for zero predictions and recall=1 for zero
    reference boundaries so those undefined denominators are visible.
    """
    if type(tolerance) is not int or tolerance < 0:
        raise BoundaryProtocolError("boundary tolerance must be a nonnegative integer")
    left, right = sorted(predicted), sorted(reference)
    if len(set(left)) != len(left) or len(set(right)) != len(right):
        raise BoundaryProtocolError("boundary offsets must be unique")
    i = j = matched = 0
    while i < len(left) and j < len(right):
        if left[i] < right[j] - tolerance:
            i += 1
        elif right[j] < left[i] - tolerance:
            j += 1
        else:
            matched += 1
            i += 1
            j += 1
    precision = matched / len(left) if left else 1.0
    recall = matched / len(right) if right else 1.0
    f1 = 2 * matched / (len(left) + len(right)) if left or right else 1.0
    return {"precision": precision, "recall": recall, "f1": f1,
            "matched": matched, "predicted": len(left), "reference": len(right),
            "tolerance": tolerance}


def segmentation_scores(predicted: Sequence[int], reference: Sequence[int], unit_count: int) -> dict:
    """WindowDiff and Pk on atomic units, equal weight for each window.

    k is half the mean reference segment length rounded half-up and clamped to
    [1,N-1]. Each of N-k windows compares positions i and i+k; boundaries counted
    are i < b <= i+k. WD compares counts; Pk compares whether count is zero.
    With a single unit there are no windows and both losses are zero.
    """
    if type(unit_count) is not int or unit_count < 1:
        raise BoundaryProtocolError("unit_count must be positive")
    for offsets in (predicted, reference):
        if len(set(offsets)) != len(offsets) or any(type(b) is not int or not 0 < b < unit_count for b in offsets):
            raise BoundaryProtocolError("segmentation boundaries must be unique interior unit edges")
    if unit_count == 1:
        return {"window_diff": 0.0, "pk": 0.0, "window_units": 0, "windows": 0}
    window = max(1, min(unit_count - 1, math.floor(unit_count / (2 * (len(reference) + 1)) + .5)))
    pred, ref = sorted(predicted), sorted(reference)
    wd = pk = 0
    for index in range(unit_count - window):
        pcount = bisect.bisect_right(pred, index + window) - bisect.bisect_right(pred, index)
        rcount = bisect.bisect_right(ref, index + window) - bisect.bisect_right(ref, index)
        wd += pcount != rcount
        pk += (pcount == 0) != (rcount == 0)
    denominator = unit_count - window
    return {"window_diff": wd / denominator, "pk": pk / denominator,
            "window_units": window, "windows": denominator}


def _distribution(values: Sequence[int]) -> dict:
    ordered = sorted(values)
    if not ordered:
        return {"count": 0, "min": 0, "median": 0, "p90": 0, "max": 0, "mean": 0}
    def quantile(fraction: float) -> float:
        position = fraction * (len(ordered) - 1)
        lo, hi = math.floor(position), math.ceil(position)
        return ordered[lo] * (hi - position) + ordered[hi] * (position - lo) if lo != hi else ordered[lo]
    return {"count": len(values), "min": ordered[0], "median": quantile(.5),
            "p90": quantile(.9), "max": ordered[-1], "mean": mean(values)}


def dependency_indicators(transcript: str, intervals: Sequence[tuple[int, int]]) -> dict:
    """Text-rule diagnostics, explicitly not annotated semantic quality labels."""
    boundaries = [start for start, _ in intervals[1:]]
    sentence_edges = set(atomic_edges(transcript))
    turns, _ = _structure(transcript, [])
    turn_edges = {turn.start for turn in turns} | {len(transcript)}
    qa_links: list[tuple[int, int]] = []
    for left, right in zip(turns, turns[1:], strict=False):
        question = _content(transcript[left.start:left.end]).rstrip()
        response = _content(transcript[right.start:right.end]).strip()
        if left.speaker != right.speaker and re.search(r"[?？][\"'’”)]*$", question) and len(response) <= 200:
            qa_links.append((left.start, right.end))
    # A link is broken if a parent boundary lies anywhere inside the source pair.
    cuts = sum(any(start < boundary < end for boundary in boundaries) for start, end in qa_links)
    return {"sentence_internal_cuts": sum(b not in sentence_edges for b in boundaries),
            "continuous_speaker_turn_internal_cuts": sum(b not in turn_edges for b in boundaries),
            "question_short_response_links": len(qa_links), "question_short_response_links_cut": cuts,
            "question_short_response_cut_rate": cuts / len(qa_links) if qa_links else None,
            "interpretation": "Indicators only: same-speaker splitting can be correct; question+short-response is an unannotated heuristic."}


def evaluate_partition(transcript: str, intervals: Sequence[tuple[int, int]],
                       reference: Sequence[ReferenceRegion]) -> dict:
    """Score one lossless, nonoverlapping source partition without any QA input."""
    _partition(intervals, len(transcript), "prediction")
    validate_reference(reference, len(transcript))
    predicted = [start for start, _ in intervals[1:]]
    gold = [r.char_start for r in reference[1:]]
    edges = atomic_edges(transcript)
    n = len(edges) - 1
    projected_pred = sorted({_project(b, edges) for b in predicted} - {0, n})
    projected_gold = sorted({_project(b, edges) for b in gold} - {0, n})
    fragments = [0] * len(reference)
    majority_chars = 0
    mixed_blocks = 0
    for start, end in intervals:
        overlaps = Counter()
        for index, region in enumerate(reference):
            overlap = max(0, min(end, region.char_end) - max(start, region.char_start))
            if overlap:
                overlaps[region.topic_id] += overlap
                fragments[index] += 1
        majority_chars += max(overlaps.values())
        mixed_blocks += len(overlaps) > 1
    return {
        "exact": boundary_scores(predicted, gold),
        "tolerant": boundary_scores(projected_pred, projected_gold, 1),
        "segmentation": segmentation_scores(projected_pred, projected_gold, n),
        "source_length_weighted_topic_purity": majority_chars / len(transcript),
        "mixed_topic_blocks": mixed_blocks,
        "fragmentation": {"per_reference_region": fragments, "mean": mean(fragments),
                          "excess": sum(count - 1 for count in fragments), "max": max(fragments)},
        "block_chars": _distribution([end - start for start, end in intervals]),
        "dependencies": dependency_indicators(transcript, intervals),
        "projection": {"atomic_units": n,
                       "predicted_boundaries_collapsed_or_endpoint": len(predicted) - len(projected_pred),
                       "reference_boundaries_collapsed_or_endpoint": len(gold) - len(projected_gold),
                       "reference_boundaries_inside_atomic_unit": sum(b not in edges for b in gold)},
        "predicted_boundaries": predicted,
    }


def _reject_qa(value: Any) -> None:
    if isinstance(value, dict):
        if {"question", "questions", "gold_spans", "expected", "cases"} & value.keys():
            raise BoundaryProtocolError("question/answer/evidence fields are forbidden in boundary input")
        for item in value.values():
            _reject_qa(item)
    elif isinstance(value, list):
        for item in value:
            _reject_qa(item)


def load_manifest(path: Path) -> dict:
    manifest = json.loads(path.read_text())
    _reject_qa(manifest)
    if manifest.get("frozen_before_candidate_scores") is not True:
        raise BoundaryProtocolError("source selection must be frozen before candidate scores")
    if manifest.get("selection_objective") != SELECTION_RULE:
        raise BoundaryProtocolError("selection objective must be the preregistered boundary objective")
    rows = manifest.get("meetings", [])
    if not rows or {r["benchmark_split"] for r in rows} != {"dev", "test"}:
        raise BoundaryProtocolError("manifest requires explicit dev and test meetings")
    if len({r["meeting_id"] for r in rows}) != len(rows) or len({r["group_id"] for r in rows}) != len(rows):
        raise BoundaryProtocolError("meeting/series groups must be unique across the benchmark")
    if len({r["transcript_sha256"] for r in rows}) != len(rows):
        raise BoundaryProtocolError("duplicate transcript hashes violate isolation")
    return manifest


def _serialize_arms(arms: dict[str, BoundaryArm]) -> dict:
    return {name: {"config": asdict(arm.config), "source_assisted": arm.source_assisted,
                   "selection_eligible": arm.selection_eligible,
                   "builder": f"{arm.builder.__module__}.{arm.builder.__name__}"}
            for name, arm in arms.items()}


def default_arms(family: str = "v3") -> dict[str, BoundaryArm]:
    from meeting_agent.semantic_chunking import (
        PARENT_CALIBRATION_CONFIGS,
        SemanticChunkingConfig,
        build_semantic_hierarchy,
    )
    if family == "refined":
        from meeting_agent.refined_semantic_chunking import (
            PARENT_REFINEMENT_CONFIGS,
            RefinedSemanticChunkingConfig,
            build_refined_semantic_hierarchy,
        )
        arms = {
            BASELINE_ID: BoundaryArm(ChunkingConfig(semantic_backend="embedding"), build_hierarchy),
            "comparison_v3_broad": BoundaryArm(
                replace(PARENT_CALIBRATION_CONFIGS["broad"], semantic_backend="embedding"),
                build_semantic_hierarchy, selection_eligible=False),
        }
        for name, config in PARENT_REFINEMENT_CONFIGS.items():
            arms[name] = BoundaryArm(replace(config, semantic_backend="embedding"), build_refined_semantic_hierarchy)
        arms["source_assisted_v31"] = BoundaryArm(
            RefinedSemanticChunkingConfig(semantic_backend="embedding"), build_refined_semantic_hierarchy, True)
        return arms
    if family != "v3":
        raise BoundaryProtocolError("unknown configuration family")
    arms = {BASELINE_ID: BoundaryArm(ChunkingConfig(semantic_backend="embedding"), build_hierarchy)}
    for name, config in PARENT_CALIBRATION_CONFIGS.items():
        arms[name] = BoundaryArm(replace(config, semantic_backend="embedding"), build_semantic_hierarchy)
    arms[SOURCE_ASSISTED_ID] = BoundaryArm(
        SemanticChunkingConfig(semantic_backend="embedding"), build_semantic_hierarchy, True)
    return arms


def _reference_from_audit(audit: dict, transcript_length: int) -> list[ReferenceRegion]:
    regions = [ReferenceRegion(row["char_start"], row["char_end"], row["topic_id"])
               for row in audit["reference_regions"]]
    validate_reference(regions, transcript_length)
    return regions


def compact_reference_audit(audit: dict) -> dict:
    """Retain exact mapping identity and source hashes without repeating word rows."""
    compact = {key: value for key, value in audit.items() if key != "word_alignments"}
    if "word_alignments" in audit:
        compact["word_alignment_count"] = len(audit["word_alignments"])
        compact["word_alignments_canonical_sha256"] = canonical_hash(audit["word_alignments"])
        compact["word_alignments_reproduction"] = "align_ami_topics(raw_root, raw_meeting_id, transcript, topic_level=0)[1][word_alignments]"
    return compact


def _source_hashes(family: str = "v3") -> dict[str, str]:
    root = Path(__file__).parent
    names = ("boundary_evaluation.py", "chunking.py", "semantic_chunking.py", "ami_topics.py", "topic_boundaries.py")
    if family == "refined":
        names += ("refined_semantic_chunking.py",)
    return {name: file_hash(root / name) for name in names if (root / name).exists()}


def evaluate_meeting(row: dict, raw_root: Path, arms: dict[str, BoundaryArm], embedder: Any,
                     reference_loader: Callable) -> dict:
    """Infer automatic arms BEFORE loading reference annotations; source arm is explicit."""
    meeting = json.loads(Path(row["meeting_path"]).read_text())
    transcript = meeting["transcript"]
    if hashlib.sha256(transcript.encode()).hexdigest() != row["transcript_sha256"]:
        raise BoundaryProtocolError("transcript changed after source selection")
    if file_hash(Path(row["topic_xml_path"])) != row["topic_xml_sha256"]:
        raise BoundaryProtocolError("topic annotation changed after source selection")
    # Deliberately pass NO aligned segments, even after stripping topic names:
    # their endpoints themselves reveal the reference boundaries.
    inferred = {name: arm.builder(row["meeting_id"], transcript, config=arm.config, embedder=embedder)
                for name, arm in arms.items() if not arm.source_assisted}
    annotations, audit = reference_loader(raw_root, row["meeting_id"].removeprefix("ami-"), transcript, topic_level=0)
    reference = _reference_from_audit(audit, len(transcript))
    inferred.update({name: arm.builder(row["meeting_id"], transcript, config=arm.config,
                                      embedder=embedder, segments=annotations)
                     for name, arm in arms.items() if arm.source_assisted})
    results = {}
    for name, hierarchy in inferred.items():
        parents = [(c.char_start, c.char_end) for c in hierarchy.parents]
        children = [(c.char_start, c.char_end) for c in hierarchy.children]
        results[name] = {"parent": evaluate_partition(transcript, parents, reference),
                         "child": evaluate_partition(transcript, children, reference),
                         "diagnostics": hierarchy.diagnostics}
    return {"meeting_id": row["meeting_id"], "group_id": row["group_id"],
            "benchmark_split": row["benchmark_split"], "transcript_sha256": row["transcript_sha256"],
            "reference_audit": compact_reference_audit(audit), "reference_regions": [asdict(r) for r in reference],
            "arms": results}


def summarize(rows: Sequence[dict], names: Sequence[str]) -> dict:
    summary = {}
    for name in names:
        parents = [row["arms"][name]["parent"] for row in rows]
        summary[name] = {"meetings": len(rows),
                         "parent_macro_exact_f1": mean(p["exact"]["f1"] for p in parents),
                         "parent_macro_tolerant_f1": mean(p["tolerant"]["f1"] for p in parents),
                         "parent_macro_window_diff": mean(p["segmentation"]["window_diff"] for p in parents),
                         "parent_macro_pk": mean(p["segmentation"]["pk"] for p in parents),
                         "parent_macro_purity": mean(p["source_length_weighted_topic_purity"] for p in parents),
                         "parent_macro_fragmentation_excess": mean(p["fragmentation"]["excess"] for p in parents),
                         "parent_total_count": sum(p["block_chars"]["count"] for p in parents)}
    return summary


def select_dev_winner(summary: dict, arms: dict[str, BoundaryArm]) -> str:
    eligible = [name for name, arm in arms.items()
                if not arm.source_assisted and arm.selection_eligible and name != BASELINE_ID]
    if not eligible:
        raise BoundaryProtocolError("no automatic candidate configs for dev selection")
    return min(eligible, key=lambda name: (-summary[name]["parent_macro_tolerant_f1"],
                                          summary[name]["parent_macro_window_diff"],
                                          summary[name]["parent_macro_fragmentation_excess"], name))


def run_boundary_evaluation(manifest_path: Path, *, split: str, output: Path,
                            selection_path: Path, embedder: Any,
                            arms: dict[str, BoundaryArm] | None = None,
                            reference_loader: Callable | None = None,
                            family: str = "v3") -> dict:
    """A test invocation requires the exact, previously written dev selection.

    Existing output/selection files are never overwritten. All dev grid results
    remain in the dev report. Test runs exactly the baseline, selected candidate,
    and separately labeled source-assisted arm, with no test-based selection.
    """
    if split not in {"dev", "test"}:
        raise BoundaryProtocolError("split must be dev or test")
    if output.exists() or (split == "dev" and selection_path.exists()):
        raise BoundaryProtocolError("refusing to overwrite an evaluation or frozen selection")
    manifest = load_manifest(manifest_path)
    manifest_sha = file_hash(manifest_path)
    all_arms = default_arms(family) if arms is None else arms
    serialized = _serialize_arms(all_arms)
    source_hashes = _source_hashes(family)
    selected = None
    if split == "test":
        selected = json.loads(selection_path.read_text())
        if selected["manifest_sha256"] != manifest_sha or selected["config_grid_sha256"] != canonical_hash(serialized):
            raise BoundaryProtocolError("test manifest/config grid differs from frozen dev selection")
        if selected["source_code_sha256"] != source_hashes:
            raise BoundaryProtocolError("evaluation or chunker source changed after dev selection")
        dev_path = Path(selected["dev_report_path"])
        if selected["dev_report_sha256"] != file_hash(dev_path):
            raise BoundaryProtocolError("dev report changed after selection")
        dev_report = json.loads(dev_path.read_text())
        if dev_report["split"] != "dev" or selected["winner"] != select_dev_winner(dev_report["summary"], all_arms):
            raise BoundaryProtocolError("selection was not generated from the dev-only objective")
        if selected.get("test_evaluation_started_at"):
            raise BoundaryProtocolError("this selection has already started its one test evaluation")
        assisted_names = [name for name, arm in all_arms.items() if arm.source_assisted]
        names = [BASELINE_ID, selected["winner"], *assisted_names]
        active = {name: all_arms[name] for name in names}
    else:
        active = all_arms
    if reference_loader is None:
        from meeting_agent.ami_topics import align_ami_topics
        reference_loader = align_ami_topics
    rows = [row for row in manifest["meetings"] if row["benchmark_split"] == split]
    identity = embedder.info() if hasattr(embedder, "info") else {"provider": "injected-test-double"}
    if split == "test":
        if selected["embedding_identity"] != identity:
            raise BoundaryProtocolError("embedding identity differs from dev")
        # Consume before inference so changing an output filename cannot rerun
        # test and silently turn a held-out set into a tuning set.
        selected["test_evaluation_started_at"] = datetime.now(UTC).isoformat()
        selected["test_report_path"] = str(output.resolve())
        selection_path.write_text(json.dumps(selected, indent=2, ensure_ascii=False) + "\n")
    preregistration = output.with_suffix(".preregistration.json")
    if preregistration.exists():
        raise BoundaryProtocolError("evaluation preregistration already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    preregistration.write_text(json.dumps({"frozen_at": datetime.now(UTC).isoformat(),
                                          "manifest_sha256": manifest_sha, "split": split,
                                          "configuration_family": family,
                                          "configuration_grid": serialized,
                                          "source_code_sha256": source_hashes,
                                          "selection_rule": SELECTION_RULE}, indent=2) + "\n")
    evaluated = [evaluate_meeting(row, Path(manifest["raw_root"]), active, embedder, reference_loader)
                 for row in rows]
    report = {"protocol_version": PROTOCOL_VERSION, "dataset_id": manifest["dataset_id"],
              "created_at": datetime.now(UTC).isoformat(), "split": split,
              "configuration_family": family,
              "manifest_sha256": manifest_sha, "configuration_grid": serialized,
              "configuration_grid_sha256": canonical_hash(serialized),
              "source_code_sha256": source_hashes,
              "embedding_identity": identity, "active_arms": list(active),
              "reference_granularity": manifest["reference_granularity"],
              "selection_rule": SELECTION_RULE,
              "metric_notes": [
                  "Source top-level topic instances are reference, not hand-authored semantic-unit labels.",
                  "Tolerant F1 projects to nearest independent sentence/newline edge, ties earlier; match within one unit.",
                  "WindowDiff/Pk use half mean reference segment length rounded half-up, with interior projected boundaries.",
                  "Child scores against coarse parent topics are descriptive oversegmentation diagnostics, not child quality acceptance.",
                  "Purity is source-character-weighted; fragmentation counts intersecting predicted blocks per contiguous reference region.",
                  "Source-assisted v3 receives reference metadata and is not evidence of automatic topic detection.",
                  "Speaker-turn internal cuts are descriptive; legitimate cross-topic monologues should split.",
              ], "meetings": evaluated, "summary": summarize(evaluated, list(active))}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    if split == "dev":
        winner = select_dev_winner(report["summary"], all_arms)
        selection = {"protocol_version": PROTOCOL_VERSION, "frozen_at": datetime.now(UTC).isoformat(),
                     "manifest_sha256": manifest_sha, "config_grid_sha256": canonical_hash(serialized),
                     "configuration_family": family,
                     "winner": winner, "winner_config": serialized[winner],
                     "dev_report_path": str(output.resolve()), "dev_report_sha256": file_hash(output),
                     "selection_rule": SELECTION_RULE, "embedding_identity": identity,
                     "source_code_sha256": source_hashes,
                     "test_evaluation_started_at": None}
        selection_path.parent.mkdir(parents=True, exist_ok=True)
        selection_path.write_text(json.dumps(selection, indent=2, ensure_ascii=False) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("data/eval/ami-topic-boundaries-v1.manifest.json"))
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--family", choices=("v3", "refined"), default="v3")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path("runtime/chunk-boundary-embeddings.sqlite"))
    args = parser.parse_args()
    from meeting_agent.config import Settings
    from meeting_agent.embeddings import OllamaEmbedder
    settings = Settings()
    embedder = OllamaEmbedder(base_url=settings.ollama_url, model=settings.embedding_model,
                             dimension=settings.embedding_dimension, timeout=settings.embedding_timeout,
                             batch_size=settings.embedding_batch_size, cache_path=args.cache,
                             num_gpu=settings.embedding_num_gpu)
    try:
        result = run_boundary_evaluation(args.manifest, split=args.split, output=args.output,
                                         selection_path=args.selection, embedder=embedder, family=args.family)
        print(json.dumps({"split": args.split, "output": str(args.output), "summary": result["summary"]}, indent=2))
    finally:
        embedder.close()
