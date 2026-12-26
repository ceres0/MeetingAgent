"""Replay frozen chunking contexts offline and separate retrieval from packing loss.

This is a post-hoc diagnostic, not a held-out evaluation or a production policy.
The embedding adapter only reads exact cached vectors; a cache miss is fatal.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import struct
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.chunking_evaluation import _canonical_hash, _children_hash, _merge
from meeting_agent.hybrid_evaluation import _interval_coverage, _load_dataset, _sha256
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.schemas import MeetingInput

ROOT = Path(__file__).resolve().parents[1]
ARMS = ("semantic_topic", "semantic_topic_overlap")
LIMITS = {
    "baseline_6_6000": (6, 6000),
    "chars_only_6_9000": (6, 9000),
    "chars_only_6_12000": (6, 12000),
    "count_only_12_6000": (12, 6000),
    "count_only_20_6000": (20, 6000),
}


class CachedEmbedder:
    """An exact, offline, read-only snapshot of previously computed embeddings."""

    def __init__(self, path: Path, fingerprint: str, dimension: int):
        self.path = Path(path).resolve()
        self.fingerprint = fingerprint
        self.dimension = dimension
        self.connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        self.connection.execute("PRAGMA query_only=ON")
        self.connection.execute("BEGIN")
        self.requests = 0
        self.used: dict[str, str] = {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            digest = _sha256(text)
            self.requests += 1
            row = self.connection.execute(
                "SELECT vector FROM embedding_cache WHERE fingerprint=? AND text_hash=?",
                (self.fingerprint, digest),
            ).fetchone()
            if row is None:
                raise RuntimeError(f"No exact cached embedding for text SHA256 {digest}")
            blob = row[0]
            if len(blob) != self.dimension * 4:
                raise RuntimeError("Cached embedding has an incorrect dimension")
            vector = list(struct.unpack(f"<{self.dimension}f", blob))
            if not all(math.isfinite(value) for value in vector) or not any(vector):
                raise RuntimeError("Cached embedding is nonfinite or zero")
            self.used[digest] = _sha256(blob)
            vectors.append(vector)
        return vectors

    def identity(self) -> dict:
        return {
            "path": str(self.path),
            "mode": "SQLite mode=ro, query_only=ON, read transaction",
            "fingerprint": self.fingerprint,
            "dimension": self.dimension,
            "encoding": "float32-little-endian",
            "available_vectors_for_fingerprint": self.connection.execute(
                "SELECT count(*) FROM embedding_cache WHERE fingerprint=?", (self.fingerprint,)
            ).fetchone()[0],
            "requested_vectors": self.requests,
            "unique_vectors_used": len(self.used),
            "used_text_hash_and_vector_hash_sha256": _canonical_hash(self.used),
            "cache_misses": 0,
            "network_requests": 0,
            "fabricated_vectors": 0,
        }

    def close(self) -> None:
        self.connection.close()


def coverage(gold: list[dict], chunks: list) -> dict:
    rows = [_interval_coverage(span["char_start"], span["char_end"], chunks) for span in gold]
    return {
        "all_evidence": all(row["complete"] for row in rows) if rows else None,
        "span_recall": mean(row["complete"] for row in rows) if rows else None,
        "complete_spans": sum(row["complete"] for row in rows),
        "gold_span_count": len(rows),
        "covered_gold_chars": sum(row["covered_chars"] for row in rows),
        "gold_span_chars": sum(row["span_chars"] for row in rows),
        "unique_context_chars": sum(end - start for start, end in _merge(
            (chunk.char_start, chunk.char_end) for chunk in chunks
        )),
        "interval_count": len(chunks),
        "spans": [{"span_id": index, **row} for index, row in enumerate(rows, 1)],
    }


def reachable_parents(hierarchy, candidates: list[dict]) -> list:
    """Match the production topic packer's every-intersecting-parent expansion."""
    by_id = {child.chunk_id: child for child in hierarchy.children}
    ordered = {}
    for candidate in candidates:
        child = by_id[candidate["chunk_id"]]
        for parent in hierarchy.parents:
            if parent.char_start < child.char_end and parent.char_end > child.char_start:
                ordered.setdefault(parent.chunk_id, parent)
    return list(ordered.values())


def full_parent_oracle(gold: list[dict], parents: list) -> dict:
    """Exact minimum-union source coverage using only complete reachable parents.

    Split gold at parent edges to turn source coverage into an exact bitset cover.
    Search only parents covering the first still-uncovered gold atom. Irrelevant
    parents cannot lower the minimum character count. This oracle allows merged
    adjacent/overlapping parents and does not reproduce rank-first packing.
    The feasibility subproblem selects at most six parents, a stricter condition
    than permitting arbitrarily many parents to merge into six source intervals.
    """
    if not gold:
        return {"applicable": False}
    gold_union = _merge((span["char_start"], span["char_end"]) for span in gold)
    relevant = [parent for parent in parents if any(
        parent.char_start < high and parent.char_end > low for low, high in gold_union
    )]
    atoms = []
    for low, high in gold_union:
        edges = sorted({low, high, *(edge for parent in relevant
                                     for edge in (parent.char_start, parent.char_end)
                                     if low < edge < high)})
        atoms.extend(zip(edges, edges[1:], strict=False))
    masks = [sum(1 << index for index, (low, high) in enumerate(atoms)
                 if parent.char_start <= low and parent.char_end >= high)
             for parent in relevant]
    full = (1 << len(atoms)) - 1
    available = 0
    for mask in masks:
        available |= mask
    result = {
        "applicable": True,
        "method": "exact exhaustive gold-atom set cover; whole reachable parents; merged source union",
        "gold_informed": True,
        "production_policy": False,
        "gold_union_chars_lower_bound": sum(high - low for low, high in gold_union),
        "relevant_parent_count": len(relevant),
        "all_gold_reachable": available == full,
        "partial_parent_cropping_allowed": False,
        "max_output_intervals": 6,
        "max_selected_parents": 6,
        "max_chars": 6000,
    }
    if available != full:
        return result | {"feasible_within_6_intervals_6000_chars": False,
                         "minimum_complete_parent_union_chars": None}
    best = None
    best_limited = None
    seen = set()

    def search(selected: int, covered: int) -> None:
        nonlocal best, best_limited
        if selected in seen:
            return
        seen.add(selected)
        chosen = [parent for index, parent in enumerate(relevant) if selected & (1 << index)]
        union = _merge((parent.char_start, parent.char_end) for parent in chosen)
        chars = sum(high - low for low, high in union)
        if covered == full:
            row = {"chars": chars, "merged_interval_count": len(union),
                   "parent_count": len(chosen), "intervals": union,
                   "parent_ids": [parent.chunk_id for parent in chosen]}
            if best is None or (chars, len(chosen)) < (best["chars"], best["parent_count"]):
                best = row
            if len(chosen) <= 6 and (best_limited is None or chars < best_limited["chars"]):
                best_limited = row
            return
        # Both objectives can only improve from a cheaper current union.
        if best is not None and best_limited is not None and chars >= max(best["chars"], best_limited["chars"]):
            return
        first_missing = (full ^ covered) & -(full ^ covered)
        for index, mask in enumerate(masks):
            if mask & first_missing:
                search(selected | (1 << index), covered | mask)

    search(0, 0)
    return result | {
        "search_states": len(seen),
        "minimum_complete_parent_union_chars": best["chars"],
        "minimum_complete_parent_union": best,
        "minimum_with_at_most_6_parents": best_limited,
        "feasible_within_6_intervals_6000_chars": best_limited is not None and best_limited["chars"] <= 6000,
        "interpretation": "Feasibility proves a gold-informed whole-parent subset exists. Infeasibility does not rule out useful source cropping or a different hierarchy.",
    }


def aggregate(rows: list[dict], arm: str) -> dict:
    answerable = [row["arms"][arm] for row in rows if row["answerable"]]
    result = {"case_count": len(rows), "answerable_count": len(answerable),
              "independent_group_count": len({row["group_id"] for row in rows}),
              "failure_classes": dict(Counter(row["failure_class"] for row in answerable))}
    for stage in ("candidate_children", "reachable_parents"):
        result[stage] = {
            "all_evidence_count": sum(row[stage]["all_evidence"] for row in answerable),
            "mean_span_recall": mean(row[stage]["span_recall"] for row in answerable),
        }
    result["counterfactuals"] = {
        name: {
            "all_evidence_count": sum(row["contexts"][name]["all_evidence"] for row in answerable),
            "mean_span_recall": mean(row["contexts"][name]["span_recall"] for row in answerable),
            "mean_context_chars": mean(row["contexts"][name]["unique_context_chars"] for row in answerable),
            "character_budget_exhausted_count": sum(row["contexts"][name]["character_budget_exhausted"]
                                                     for row in answerable),
            "interval_budget_exhausted_count": sum(row["contexts"][name]["interval_budget_exhausted"]
                                                    for row in answerable),
            "improved_case_ids": [case["case_id"] for case in rows if case["answerable"]
                                  and case["arms"][arm]["contexts"][name]["all_evidence"]
                                  and not case["arms"][arm]["contexts"]["baseline_6_6000"]["all_evidence"]],
            "regressed_case_ids": [case["case_id"] for case in rows if case["answerable"]
                                   and not case["arms"][arm]["contexts"][name]["all_evidence"]
                                   and case["arms"][arm]["contexts"]["baseline_6_6000"]["all_evidence"]],
        } for name in LIMITS
    }
    result["full_parent_oracle"] = {
        "feasible_count": sum(row["full_parent_oracle"]["feasible_within_6_intervals_6000_chars"]
                              for row in answerable),
        "failed_baseline_but_feasible_count": sum(
            row["full_parent_oracle"]["feasible_within_6_intervals_6000_chars"]
            and not row["contexts"]["baseline_6_6000"]["all_evidence"] for row in answerable),
    }
    return result


def diagnose(dataset_path: Path, original_path: Path, cache_path: Path) -> dict:
    original = json.loads(original_path.read_bytes())
    dataset, dataset_hash = _load_dataset(dataset_path)
    if original["dataset"]["sha256"] != dataset_hash:
        raise RuntimeError("Dataset differs from the frozen report")
    source_checks = {name: _sha256((ROOT / "src/meeting_agent" / name).read_bytes()) == digest
                     for name, digest in original["source_sha256"].items()}
    if not all(source_checks.values()):
        raise RuntimeError("Production source differs from the frozen evaluation")
    cases = {case["case_id"]: case for case in dataset["cases"]}
    meetings = {meeting["meeting_id"]: meeting for meeting in dataset["meetings"]}
    builds = {(row["source_meeting_id"], row["arm"]): row for row in original["builds"]}
    embedding = original["embedding"]
    embedder = CachedEmbedder(cache_path, embedding["fingerprint"], embedding["dimension"])
    hierarchies = {}
    checks = []
    try:
        for meeting_id in dict.fromkeys(case["source_meeting_id"] for case in original["cases"]):
            meeting = meetings[meeting_id]
            source = MeetingInput(title=meeting["title"], transcript=meeting["transcript"],
                                  meeting_date=meeting.get("meeting_date"), segments=meeting.get("segments", []))
            for arm in ARMS:
                config = ChunkingConfig(**original["protocol"]["arms"][arm])
                hierarchy = build_hierarchy(meeting_id, source.transcript, config=config,
                                            segments=source.segments, embedder=embedder)
                build = builds[meeting_id, arm]
                check = {"meeting_id": meeting_id, "arm": arm,
                         "source_sha256": _sha256(source.transcript),
                         "source_matches": _sha256(source.transcript) == build["source_sha256"],
                         "children_sha256": _children_hash(hierarchy.children),
                         "children_match": _children_hash(hierarchy.children) == build["children_sha256"],
                         "parents_match": _canonical_hash([(p.char_start, p.char_end) for p in hierarchy.parents])
                         == build["parent_intervals_sha256"]}
                if not all(check[key] for key in ("source_matches", "children_match", "parents_match")):
                    raise RuntimeError(f"Frozen hierarchy mismatch: {meeting_id}, {arm}")
                checks.append(check)
                hierarchies[meeting_id, arm] = hierarchy
        rows = []
        for saved in original["cases"]:
            case = cases[saved["case_id"]]
            if _sha256(case["question"]) != saved["question_sha256"]:
                raise RuntimeError("Question differs from original report")
            row = {key: saved[key] for key in ("case_id", "source_meeting_id", "benchmark_split",
                                              "language", "group_id", "answerable", "tags")}
            row["arms"] = {}
            for arm in ARMS:
                result = saved["arms"][arm]
                hierarchy = hierarchies[saved["source_meeting_id"], arm]
                candidates = result["diagnostics"]["candidate_ranks"]
                if _canonical_hash(candidates) != result["candidate_ranking_sha256"]:
                    raise RuntimeError("Candidate ranking hash mismatch")
                by_id = {child.chunk_id: child for child in hierarchy.children}
                children = [by_id[candidate["chunk_id"]] for candidate in candidates]
                parents = reachable_parents(hierarchy, candidates)
                gold = case["expected"]["gold_spans"]
                contexts = {}
                for name, (count, chars) in LIMITS.items():
                    evidence, diagnostics = pack_parent_context(hierarchy, candidates, case["question"],
                                                                top_k=count, max_chars=chars)
                    evidence_rows = [{"chunk_id": chunk.chunk_id, "char_start": chunk.char_start,
                                      "char_end": chunk.char_end, "text_sha256": _sha256(chunk.text)}
                                     for chunk in evidence]
                    if name == "baseline_6_6000" and evidence_rows != result["evidence"]:
                        raise RuntimeError(f"Original evidence replay mismatch: {case['case_id']}, {arm}")
                    contexts[name] = coverage(gold, evidence) | {
                        "top_k": count, "max_chars": chars, "evidence": evidence_rows,
                        "selected": diagnostics["selected"],
                        "character_budget_exhausted": diagnostics["context_chars"] == chars,
                        "interval_budget_exhausted": len(evidence) == count,
                        "merged_source_interval_count": len(_merge(
                            (chunk.char_start, chunk.char_end) for chunk in evidence)),
                        "selected_fragments_under_200_chars": sum(len(chunk.text) < 200 for chunk in evidence),
                    }
                child_coverage = coverage(gold, children)
                parent_coverage = coverage(gold, parents)
                baseline = contexts["baseline_6_6000"]
                if baseline["all_evidence"] != result["context_all_evidence"]:
                    raise RuntimeError("Coverage scoring differs from frozen result")
                failure = "unanswerable" if not saved["answerable"] else (
                    "already_complete" if baseline["all_evidence"] else
                    "reachable_but_dropped" if parent_coverage["all_evidence"] else
                    "unreachable_with_current_candidates"
                )
                row["arms"][arm] = {
                    "baseline_exact_replay": True, "candidate_ranking_unchanged": True,
                    "candidate_children": child_coverage, "reachable_parents": parent_coverage,
                    "reachable_parent_intervals": [[parent.char_start, parent.char_end] for parent in parents],
                    "failure_class": failure, "contexts": contexts,
                    "full_parent_oracle": full_parent_oracle(gold, parents),
                    "missing_baseline_spans": [
                        {"span_id": index, "char_start": span["char_start"], "char_end": span["char_end"],
                         "candidate_child_complete": child_coverage["spans"][index - 1]["complete"],
                         "reachable_parent_complete": parent_coverage["spans"][index - 1]["complete"],
                         "baseline_covered_chars": baseline["spans"][index - 1]["covered_chars"]}
                        for index, span in enumerate(gold, 1) if not baseline["spans"][index - 1]["complete"]
                    ],
                }
            rows.append(row)
        return {
            "diagnostic_version": "frozen-chunking-context-replay-v1",
            "generated_at": datetime.now(UTC).isoformat(),
            "status": "completed",
            "dataset": {"path": str(dataset_path.resolve()), "sha256": dataset_hash},
            "original_report": {"path": str(original_path.resolve()), "sha256": _sha256(original_path.read_bytes())},
            "script_sha256": _sha256(Path(__file__).read_bytes()),
            "source_sha256": original["source_sha256"], "source_checks": source_checks,
            "embedding": embedding, "cache": embedder.identity(),
            "hierarchy_checks": checks,
            "protocol": {
                "candidate_set": "Frozen hybrid report candidate_ranks, no reranking or new retrieval",
                "hierarchy": "Exact frozen arm configurations rebuilt from original source and cached BGE-M3 vectors",
                "arms": {arm: original["protocol"]["arms"][arm] for arm in ARMS},
                "counterfactual_limits": {name: {"top_k": count, "max_chars": chars}
                                          for name, (count, chars) in LIMITS.items()},
                "reachable_parents": "Union of every parent intersecting at least one frozen candidate child, before context budgets",
                "oracle": "Gold-informed, full-parent restricted feasibility only; not a production algorithm or validated performance",
            },
            "limitations": [
                "Post-hoc dev/test diagnostics; no new held-out validation, answer generation, or answer accuracy measurement.",
                "Original gold annotations are agent-authored/source-checked and not human verified; only one sufficient evidence set is labeled.",
                "Oracle outcomes are conditioned on this reachable parent universe. Source cropping may beat the whole-parent restriction.",
                "Whole-parent oracle selects at most six original parent intervals and budgets their deduplicated source union; baseline packer retains separately selected fragments. This is a stricter oracle family than merging arbitrarily many parents into six output intervals.",
                "Budget changes preserve parent segmentation (including its 6000-character parent cap); only final packing limits change.",
                "Results use exact cached vectors from the report fingerprint without current model revalidation or network access.",
            ],
            "summary": {split: {arm: aggregate([row for row in rows if split == "all" or row["benchmark_split"] == split], arm)
                                 for arm in ARMS} for split in ("all", "dev", "test")},
            "cases": rows,
        }
    finally:
        embedder.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/local/meeting-corpus/evaluation/hybrid-qa-v1.json")
    parser.add_argument("--report", type=Path, default=ROOT / "reports/chunking-real-hybrid-embedding-v2.json")
    parser.add_argument("--cache", type=Path, default=ROOT / "runtime/chunking-evaluation/embedding-cache.db")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/chunking-context-diagnosis.json")
    args = parser.parse_args()
    result = diagnose(args.dataset, args.report, args.cache)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"status": result["status"], "output": str(args.output), "summary": result["summary"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
