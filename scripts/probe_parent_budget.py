"""One fixed, diagnostic-only parent budget allocation probe on known cases.

This does not change production retrieval. Saved candidate rankings are replayed;
cached real embeddings are used only to reconstruct the original hierarchies.
The balanced packer never receives a case, expected field, or gold annotation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from meeting_agent.chunking import ChunkHierarchy, ChunkingConfig, build_hierarchy, slice_chunk
from meeting_agent.chunking_evaluation import _canonical_hash, _children_hash, _context_efficiency
from meeting_agent.hybrid_evaluation import _load_dataset, _score
from meeting_agent.parent_context import _around_hit, pack_parent_context
from meeting_agent.schemas import Chunk, MeetingInput

ARMS = ("semantic_topic", "semantic_topic_overlap")
TOP_K = 6
MAX_CHARS = 6000
CANDIDATE_LIMIT = 20
# Recorded from the first completed run, before its outcomes were inspected.
INITIAL_POLICY_FROZEN_AT = "2026-09-15T13:55:03.438595+00:00"
POLICY = {
    "version": "diagnostic-balanced-parent-v1",
    "anchor_selection": "First up to six distinct source parents in saved candidate rank and source-parent order; skip source cores overlapping an already reserved anchor.",
    "anchor_core": "Complete intersection of the ranked child and its source parent; no gold, expected labels, or query rewrite.",
    "overlap_policy": "Partition overlapping parent territories at the midpoint of the gap between adjacent anchor cores.",
    "allocation": "Reserve every anchor core, then allocate each remaining character to the lowest allocated uncapped parent, breaking ties by anchor rank. With six unrestricted parents, 1000 characters each; unused capacity is redistributed.",
    "crop": "Existing verbatim around-hit crop within the assigned parent territory.",
    "iteration": "One policy specified before probe outcomes; no score-driven parameter search or iteration.",
}


def balanced_parent_context(
    hierarchy: ChunkHierarchy, candidates: list[dict], question: str,
    *, top_k: int = TOP_K, max_chars: int = MAX_CHARS,
) -> tuple[list[Chunk], dict]:
    """Reserve ranked anchors before fair expansion; annotation-free API."""
    if hierarchy.config.parent_strategy != "topic" or top_k < 1 or max_chars < 1:
        raise ValueError("Probe expects topic parents and positive limits")
    children = {chunk.chunk_id: chunk for chunk in hierarchy.children}
    if len(children) != len(hierarchy.children):
        raise ValueError("Duplicate child IDs")
    if any(row["chunk_id"] not in children for row in candidates):
        raise ValueError("Unknown candidate")
    if len({chunk.meeting_id for chunk in [*hierarchy.parents, *hierarchy.children]}) != 1:
        raise ValueError("One meeting required")
    anchors: list[dict] = []
    attempted: set[str] = set()
    skipped_duplicate_cores = 0
    for row in candidates:
        child = children[row["chunk_id"]]
        for parent in hierarchy.parents:
            low = max(parent.char_start, child.char_start)
            high = min(parent.char_end, child.char_end)
            if low >= high or parent.chunk_id in attempted:
                continue
            attempted.add(parent.chunk_id)
            if any(low < item["core_high"] and high > item["core_low"] for item in anchors):
                skipped_duplicate_cores += 1
                continue
            anchors.append({"parent": parent, "child": child, "candidate_rank": row["rank"],
                            "core_low": low, "core_high": high,
                            "low": parent.char_start, "high": parent.char_end})
            if len(anchors) == top_k:
                break
        if len(anchors) == top_k:
            break
    if not anchors:
        return [], {"policy": POLICY["version"], "selected": [], "context_chars": 0}

    # Disjoint source territories preserve every reserved core, including when
    # optional parent overlap produces overlapping original parent bounds.
    ordered = sorted(anchors, key=lambda item: item["core_low"])
    for left, right in zip(ordered, ordered[1:], strict=False):
        cut = (left["core_high"] + right["core_low"]) // 2
        left["high"] = min(left["high"], cut)
        right["low"] = max(right["low"], cut)
    allocated = [item["core_high"] - item["core_low"] for item in anchors]
    capacities = [item["high"] - item["low"] for item in anchors]
    if sum(allocated) > max_chars:
        raise ValueError("Fixed probe budget cannot reserve every selected anchor")
    remaining = max_chars - sum(allocated)
    while remaining:
        eligible = [index for index in range(len(anchors)) if allocated[index] < capacities[index]]
        if not eligible:
            break
        index = min(eligible, key=lambda index: (allocated[index], index))
        allocated[index] += 1
        remaining -= 1

    selected, details = [], []
    for item, budget in zip(anchors, allocated, strict=True):
        territory = slice_chunk(item["parent"], item["low"], item["high"])
        chunk = _around_hit(territory, item["child"], question, budget)
        if not (chunk.char_start <= item["core_low"] < item["core_high"] <= chunk.char_end):
            raise ValueError("Probe crop lost its reserved anchor")
        selected.append(chunk)
        details.append({"parent_id": item["parent"].chunk_id,
                        "anchor_chunk_id": item["child"].chunk_id,
                        "candidate_rank": item["candidate_rank"],
                        "anchor_core": [item["core_low"], item["core_high"]],
                        "original_parent": [item["parent"].char_start, item["parent"].char_end],
                        "territory": [item["low"], item["high"]],
                        "allocated_chars": budget,
                        "selected_span": [chunk.char_start, chunk.char_end]})
    _check_context(hierarchy.transcript, selected, top_k, max_chars)
    return selected, {"policy": POLICY["version"], "selected": details,
                      "skipped_duplicate_anchor_cores": skipped_duplicate_cores,
                      "context_chars": sum(len(chunk.text) for chunk in selected)}


def _check_context(transcript: str, chunks: list[Chunk], top_k: int, max_chars: int) -> None:
    assert len(chunks) <= top_k
    assert sum(len(chunk.text) for chunk in chunks) <= max_chars
    ordered = sorted(chunks, key=lambda chunk: chunk.char_start)
    for chunk in ordered:
        assert 0 <= chunk.char_start < chunk.char_end <= len(transcript)
        assert chunk.text == transcript[chunk.char_start:chunk.char_end]
    for left, right in zip(ordered, ordered[1:], strict=False):
        assert left.char_end <= right.char_start


def _summary(rows: list[dict]) -> dict:
    answerable = [row for row in rows if row["answerable"]]
    result = {"case_count": len(rows), "answerable_case_count": len(answerable)}
    for arm in ARMS:
        arm_rows = [row["arms"][arm] for row in answerable]
        wins = [row["case_id"] for row in answerable
                if row["arms"][arm]["probe"]["context_all_evidence"]
                and not row["arms"][arm]["baseline"]["context_all_evidence"]]
        losses = [row["case_id"] for row in answerable
                  if row["arms"][arm]["baseline"]["context_all_evidence"]
                  and not row["arms"][arm]["probe"]["context_all_evidence"]]
        result[arm] = {
            "baseline_all_evidence": sum(row["baseline"]["context_all_evidence"] for row in arm_rows),
            "probe_all_evidence": sum(row["probe"]["context_all_evidence"] for row in arm_rows),
            "all_evidence_win_case_ids": wins, "all_evidence_loss_case_ids": losses,
            "interpretation": "mixed, net negative" if wins and losses and len(losses) > len(wins) else "mixed" if wins and losses else "improved on this regression set" if wins else "negative" if losses else "unchanged all-evidence count",
            "baseline_mean_context_span_recall": mean(row["baseline"]["context_span_recall"] for row in arm_rows),
            "probe_mean_context_span_recall": mean(row["probe"]["context_span_recall"] for row in arm_rows),
            "baseline_mean_context_chars_answerable": mean(row["baseline"]["context_chars"] for row in arm_rows),
            "probe_mean_context_chars_answerable": mean(row["probe"]["context_chars"] for row in arm_rows),
            "baseline_total_complete_gold_spans": sum(sum(span["context"]["complete"] for span in row["baseline"]["gold_spans"]) for row in arm_rows),
            "probe_total_complete_gold_spans": sum(sum(span["context"]["complete"] for span in row["probe"]["gold_spans"]) for row in arm_rows),
            "span_recall_increased_case_ids": [row["case_id"] for row in answerable if row["arms"][arm]["span_recall_delta"] > 0],
            "span_recall_decreased_case_ids": [row["case_id"] for row in answerable if row["arms"][arm]["span_recall_delta"] < 0],
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("data/local/meeting-corpus/evaluation/hybrid-qa-v1.json"))
    parser.add_argument("--report", type=Path, default=Path("reports/chunking-real-hybrid-embedding-v2.json"))
    parser.add_argument("--cache", type=Path, default=Path("runtime/chunking-evaluation/embedding-cache.db"))
    parser.add_argument("--output", type=Path, default=Path("reports/chunking-parent-budget-probe.json"))
    args = parser.parse_args()
    frozen_at = datetime.now(UTC).isoformat()
    script_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    # Policy and implementation are fixed above before dataset or outcome loading.
    from diagnose_chunking_context import CachedEmbedder

    report_raw = args.report.read_bytes()
    reference = json.loads(report_raw)
    data, dataset_hash = _load_dataset(args.dataset)
    assert dataset_hash == reference["dataset"]["sha256"]
    assert reference["protocol"]["mode"] == "hybrid"
    assert reference["protocol"]["semantic_backend"] == "embedding"
    assert reference["protocol"]["candidate_limit"] == CANDIDATE_LIMIT
    assert reference["protocol"]["top_k"] == TOP_K
    assert reference["protocol"]["max_context_chars"] == MAX_CHARS
    embedding = reference["embedding"]
    embedder = CachedEmbedder(args.cache, embedding["fingerprint"], embedding["dimension"])
    sources = {row["meeting_id"]: MeetingInput(title=row["title"], transcript=row["transcript"],
                                              segments=row.get("segments", [])) for row in data["meetings"]}
    builds = {(row["source_meeting_id"], row["arm"]): row for row in reference["builds"]}
    configurations = {arm: ChunkingConfig(**reference["protocol"]["arms"][arm]) for arm in ARMS}
    hierarchies = {}
    try:
        for identifier, source in sources.items():
            for arm in ARMS:
                hierarchy = build_hierarchy(identifier, source.transcript,
                                            config=configurations[arm], segments=source.segments,
                                            embedder=embedder)
                original = builds[identifier, arm]
                assert _children_hash(hierarchy.children) == original["children_sha256"]
                assert _canonical_hash([(parent.char_start, parent.char_end) for parent in hierarchy.parents]) == original["parent_intervals_sha256"]
                hierarchies[identifier, arm] = hierarchy
            print(f"Rebuilt and verified {identifier}", flush=True)
        reference_cases = {row["case_id"]: row for row in reference["cases"]}
        rows = []
        for case in data["cases"]:
            old = reference_cases[case["case_id"]]
            assert hashlib.sha256(case["question"].encode()).hexdigest() == old["question_sha256"]
            row = {"case_id": case["case_id"], "source_meeting_id": case["meeting_id"],
                   "benchmark_split": case["benchmark_split"], "answerable": case["expected"]["type"] == "answer",
                   "arms": {}}
            for arm in ARMS:
                hierarchy = hierarchies[case["meeting_id"], arm]
                ranks = old["arms"][arm]["diagnostics"]["candidate_ranks"]
                assert len(ranks) <= CANDIDATE_LIMIT
                assert _canonical_hash(ranks) == old["arms"][arm]["candidate_ranking_sha256"]
                baseline, _ = pack_parent_context(hierarchy, ranks, case["question"], top_k=TOP_K, max_chars=MAX_CHARS)
                probe, packing = balanced_parent_context(hierarchy, ranks, case["question"], top_k=TOP_K, max_chars=MAX_CHARS)
                _check_context(hierarchy.transcript, baseline, TOP_K, MAX_CHARS)
                children = {child.chunk_id: child for child in hierarchy.children}
                candidates = [children[item["chunk_id"]] for item in ranks]
                # Gold reaches scoring only, after both packers finish.
                before = _score(case, candidates, baseline) | _context_efficiency(case, baseline)
                after = _score(case, candidates, probe) | _context_efficiency(case, probe)
                for key in ("evidence", "context_all_evidence", "context_span_recall", "context_chars", "context_window_count"):
                    assert before[key] == old["arms"][arm][key], (case["case_id"], arm, key)
                gained = [left["span_id"] for left, right in zip(before["gold_spans"], after["gold_spans"], strict=True)
                          if not left["context"]["complete"] and right["context"]["complete"]]
                lost = [left["span_id"] for left, right in zip(before["gold_spans"], after["gold_spans"], strict=True)
                        if left["context"]["complete"] and not right["context"]["complete"]]
                row["arms"][arm] = {"baseline": before, "probe": after, "packing": packing,
                                    "gained_span_ids": gained, "lost_span_ids": lost,
                                    "span_recall_delta": after["context_span_recall"] - before["context_span_recall"] if row["answerable"] else None,
                                    "context_chars_delta": after["context_chars"] - before["context_chars"]}
            rows.append(row)
        result = {
            "status": "completed", "purpose": "Exploratory diagnostic on known regression cases; not validation or a production recommendation",
            "parameters_frozen_at": INITIAL_POLICY_FROZEN_AT, "run_started_at": frozen_at,
            "policy_changes_after_first_result": "none; lint and report provenance only",
            "script_sha256": script_hash,
            "reference_report": str(args.report), "reference_report_sha256": hashlib.sha256(report_raw).hexdigest(),
            "dataset_sha256": dataset_hash, "embedding": embedding,
            "cache": embedder.identity(),
            "policy": POLICY, "controls": {"candidate_limit": CANDIDATE_LIMIT, "top_k": TOP_K,
                                              "max_chars": MAX_CHARS, "arms": list(ARMS),
                                              "ranking": "exact saved rankings; no retrieval rerun",
                                              "baseline_replay": "All 72 baseline contexts and evidence scores match reference exactly"},
            "limitations": ["Both historical dev and test are now known regression cases.",
                            "This is one fixed probe; no independent holdout or model answer evaluation.",
                            "Shortening parent context can remove useful adjacent evidence and coreference.",
                            "Cached embeddings reconstruct hierarchy; current provider identity is not revalidated.",
                            "Only one annotated evidence set is scored; absence of a label does not imply useless text."],
            "summary": _summary(rows), "by_original_split": {split: _summary([row for row in rows if row["benchmark_split"] == split]) for split in ("dev", "test")},
            "cases": rows,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    finally:
        embedder.close()


if __name__ == "__main__":
    main()
