"""Read-only replay of saved retrieval routes; no source/model/threshold changes."""

import hashlib
import json
import sqlite3
import struct
from pathlib import Path
from statistics import mean

from meeting_agent.chunking import ChunkingConfig, build_hierarchy
from meeting_agent.chunking_evaluation import _children_hash
from meeting_agent.hybrid_evaluation import _interval_coverage, _load_dataset
from meeting_agent.hybrid_retrieval import rrf
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.schemas import TranscriptSegment

ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = ROOT / "reports/chunking-real-hybrid-embedding-v2.json"
DATA_PATH = ROOT / "data/local/meeting-corpus/evaluation/hybrid-qa-v1.json"


class FrozenVectors:
    """Only exact cached vectors under the recorded model fingerprint are accepted."""

    def __init__(self, fingerprint, dimension):
        path = ROOT / "runtime/chunking-evaluation/embedding-cache.db"
        self.connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        self.fingerprint, self.dimension = fingerprint, dimension
        self.hits = 0

    def embed(self, texts):
        vectors = []
        for text in texts:
            row = self.connection.execute(
                "SELECT vector FROM embedding_cache WHERE fingerprint=? AND text_hash=?",
                (self.fingerprint, hashlib.sha256(text.encode()).hexdigest()),
            ).fetchone()
            if row is None or len(row[0]) != 4 * self.dimension:
                raise ValueError("frozen embedding cache is incomplete")
            vectors.append(list(struct.unpack(f"<{self.dimension}f", row[0])))
            self.hits += 1
        return vectors


def coverage(case, chunks):
    spans = [_interval_coverage(span["char_start"], span["char_end"], chunks)
             for span in case["expected"]["gold_spans"]]
    return {"all_evidence": all(span["complete"] for span in spans),
            "span_recall": mean(span["complete"] for span in spans),
            "span_complete": [span["complete"] for span in spans]}


def reachable(hierarchy, candidates):
    return [parent for parent in hierarchy.parents
            if any(parent.char_start < child.char_end and parent.char_end > child.char_start
                   for child in candidates)]


def main():
    original = json.loads(REPORT_PATH.read_text())
    data, digest = _load_dataset(DATA_PATH)
    assert digest == original["dataset"]["sha256"]
    cases = {case["case_id"]: case for case in data["cases"]}
    meetings = {meeting["meeting_id"]: meeting for meeting in data["meetings"]}
    embedder = FrozenVectors(original["embedding"]["fingerprint"], original["embedding"]["dimension"])
    hierarchies = {}
    output = {
        "protocol": "saved-route-fusion-diagnostic-v1", "dataset_sha256": digest,
        "source_report_sha256": hashlib.sha256(REPORT_PATH.read_bytes()).hexdigest(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "embedding_fingerprint": embedder.fingerprint,
        "notes": [
            "Frozen cached BGE-M3 vectors; no inference, network, planner or answer model.",
            "Saved BM25 and dense routes each contain at most20; union is not a new wider search.",
            "Changing fused20 to fused40 retains the same saved routes and 6/6000 return budget.",
            "Reachable-parent coverage ignores both budgets and is not achieved context coverage.",
            "Known regression dataset; exploratory diagnosis, not held-out improvement validation.",
        ], "cases": [],
    }
    try:
        for recorded in original["cases"]:
            if not recorded["answerable"]:
                continue
            case = cases[recorded["case_id"]]
            source = meetings[case["meeting_id"]]
            for arm in ("semantic_topic", "semantic_topic_overlap"):
                key = source["meeting_id"], arm
                if key not in hierarchies:
                    hierarchy = build_hierarchy(source["meeting_id"], source["transcript"],
                        config=ChunkingConfig(**original["protocol"]["arms"][arm]),
                        segments=[TranscriptSegment.model_validate(s) for s in source.get("segments", [])],
                        embedder=embedder)
                    built = next(b for b in original["builds"]
                                 if b["source_meeting_id"] == source["meeting_id"] and b["arm"] == arm)
                    assert _children_hash(hierarchy.children) == built["children_sha256"]
                    hierarchies[key] = hierarchy
                hierarchy = hierarchies[key]
                by_id = {child.chunk_id: child for child in hierarchy.children}
                saved = recorded["arms"][arm]
                routes = saved["diagnostics"]["query_routes"]
                assert len(routes) == 1
                route = routes[0]
                rankings = [[{"chunk_id": identifier} for identifier in route[name]]
                            for name in ("bm25_ids", "dense_ids")]
                fused = rrf(rankings, limit=20)
                assert fused == saved["diagnostics"]["candidate_ranks"]
                replay, _ = pack_parent_context(hierarchy, fused, case["question"])
                assert [(c.char_start, c.char_end) for c in replay] == [
                    (c["char_start"], c["char_end"]) for c in saved["evidence"]]
                fused40 = rrf(rankings, limit=40)
                enlarged, _ = pack_parent_context(hierarchy, fused40, case["question"])
                inventory = {
                    "bm25_route": route["bm25_ids"], "dense_route": route["dense_ids"],
                    "fused20": [row["chunk_id"] for row in fused],
                    "route_union": list(dict.fromkeys(route["bm25_ids"] + route["dense_ids"])),
                }
                row = {"case_id": case["case_id"], "arm": arm,
                       "benchmark_split": case["benchmark_split"], "routes": {},
                       "original_context": coverage(case, replay),
                       "fused40_context": coverage(case, enlarged),
                       "gold_span_count": len(case["expected"]["gold_spans"]),
                       "gold_chars_sum": sum(s["char_end"] - s["char_start"]
                                             for s in case["expected"]["gold_spans"])}
                for name, identifiers in inventory.items():
                    children = [by_id[identifier] for identifier in identifiers]
                    row["routes"][name] = {"candidate_count": len(children),
                        "children": coverage(case, children),
                        "reachable_parents": coverage(case, reachable(hierarchy, children))}
                row["lost_complete_spans_in_fusion"] = [index + 1 for index, (before, after) in enumerate(
                    zip(row["routes"]["route_union"]["children"]["span_complete"],
                        row["routes"]["fused20"]["children"]["span_complete"], strict=True))
                    if before and not after]
                output["cases"].append(row)
        output["summaries"] = {}
        for arm in ("semantic_topic", "semantic_topic_overlap"):
            rows = [row for row in output["cases"] if row["arm"] == arm]
            summary = {"answerable_count": len(rows), "routes": {}}
            for name in ("bm25_route", "dense_route", "fused20", "route_union"):
                summary["routes"][name] = {level: {
                    "complete_cases": sum(row["routes"][name][level]["all_evidence"] for row in rows),
                    "macro_span_recall": mean(row["routes"][name][level]["span_recall"] for row in rows),
                } for level in ("children", "reachable_parents")}
            for context in ("original_context", "fused40_context"):
                summary[context] = {"complete_cases": sum(row[context]["all_evidence"] for row in rows),
                                    "macro_span_recall": mean(row[context]["span_recall"] for row in rows)}
            summary["fusion_loses_some_complete_spans_cases"] = [
                row["case_id"] for row in rows if row["lost_complete_spans_in_fusion"]]
            summary["fused40_wins"] = [row["case_id"] for row in rows
                                      if row["fused40_context"]["all_evidence"]
                                      and not row["original_context"]["all_evidence"]]
            summary["fused40_losses"] = [row["case_id"] for row in rows
                                        if row["original_context"]["all_evidence"]
                                        and not row["fused40_context"]["all_evidence"]]
            output["summaries"][arm] = summary
        output["cached_vector_hits"] = embedder.hits
        target = ROOT / "reports/chunking-candidate-diagnosis.json"
        target.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(output["summaries"], ensure_ascii=False, indent=2))
    finally:
        embedder.connection.close()


if __name__ == "__main__":
    main()
