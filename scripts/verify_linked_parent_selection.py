"""Verify optional linked return selection through the real offline service path."""

from __future__ import annotations

import json
import sqlite3
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from evaluate_cross_parent_context import V3, load_inputs
from trace_dependency_experiment import dump, score, sha

from meeting_agent.chunking import slice_chunk
from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.local_reranker import digest
from meeting_agent.retrieval_metrics import ranked_metrics

STUDY = Path("reports/anchor-budget-v1")


def _hierarchy_digest(hierarchy):
    return digest(json.dumps({
        "children": [child.model_dump(mode="json") for child in hierarchy.children],
        "parents": [parent.model_dump(mode="json") for parent in hierarchy.parents],
        "transcript": hierarchy.transcript,
        "config": asdict(hierarchy.config), "diagnostics": hierarchy.diagnostics,
    }, sort_keys=True, ensure_ascii=False))


def main():
    path, output = STUDY / "replay", STUDY / "service-validation.json"
    if output.exists():
        raise FileExistsError("refusing to overwrite completed service validation")
    manifest = json.loads((path / "manifest.json").read_text())
    assert json.loads((path / "summary.json").read_text())["status"] == "completed"
    frozen = manifest["source_sha256"] | manifest["input_sha256"] | manifest["protocol_sha256"]
    for name, expected in frozen.items():
        assert sha(Path(name)) == expected, ("frozen_input_changed_before_validation", name)
    for name, expected in manifest["source_sha256"].items():
        assert sha(path / "source" / Path(name).name) == expected, ("snapshot_changed", name)

    cases, hierarchies = load_inputs()
    assert len(cases) == 60 and len({case["question_id"] for case in cases}) == 60
    evaluation_file = path / "per_question.jsonl"
    reference = {row["question_id"]: row for row in map(json.loads, evaluation_file.read_text().splitlines())}
    assert set(reference) == {case["question_id"] for case in cases}
    old_route_file = Path("reports/retrieval-progression-v1/01-depth/routes.jsonl")
    old_routes = {row["question_id"]: row for row in map(json.loads, old_route_file.read_text().splitlines())}
    newest = {row["question_id"]: row for row in json.loads((V3 / "candidates.json").read_text())}
    cache_path = Path("runtime/cross-parent-context-v1/scores.sqlite")
    identity_file = Path("reports/cross-parent-context-v1/experiment/inference/identity.json")
    identity = json.loads(identity_file.read_text())
    integration_files = [Path("src/meeting_agent") / name for name in (
        "model_reranking.py", "config.py", "hybrid_retrieval.py", "local_reranker.py",
    )]
    live_code_sha = {str(file): sha(file) for file in integration_files}
    immutable_files = frozen | live_code_sha | {str(file): sha(file) for file in (
        evaluation_file, path / "manifest.json", path / "summary.json", old_route_file,
        cache_path, identity_file, Path(__file__),
    )}
    hierarchy_digests = {mid: _hierarchy_digest(hierarchy) for mid, hierarchy in hierarchies.items()}
    cache = sqlite3.connect(cache_path.resolve().as_uri() + "?mode=ro", uri=True)
    cache.execute("PRAGMA query_only=ON")
    cache_hits = service_calls = model_score_calls = 0
    records, restorations = [], []

    class Scores:
        fingerprint = identity["fingerprint"]

        def score(self, question, texts):
            nonlocal cache_hits, model_score_calls
            assert question == self.question
            assert texts == self.original_child_texts, "model input differs from frozen raw children"
            model_score_calls += 1
            result = []
            for text in texts:
                stored = cache.execute(
                    "SELECT score,tokens FROM scores WHERE fingerprint=? AND query_hash=? AND text_hash=?",
                    (self.fingerprint, digest(question), digest(text)),
                ).fetchone()
                if stored is None:
                    raise ValueError("missing frozen model score; validation never runs inference")
                cache_hits += 1
                result.append({"score": stored[0], "pair_tokens": stored[1], "cached": True})
            return result

    class Index:
        def search(self, workspace, meeting, children, question, **kwargs):
            assert workspace == "linked-parent-service-validation"
            assert meeting == self.meeting and question == self.question
            assert kwargs == {"limit": 20, "exact": True}
            assert children is self.children
            return self.rows[:20]

    def no_network(*args, **kwargs):
        raise AssertionError("offline validation must not open network connections")

    index, scorer = Index(), Scores()
    try:
        with ExitStack() as stack:
            for target in ("socket.create_connection", "socket.socket.connect", "socket.socket.connect_ex"):
                stack.enter_context(patch(target, no_network))
            for case in cases:
                qid, mid = case["question_id"], case["meeting_id"]
                hierarchy = hierarchies[mid]
                children = {child.chunk_id: child for child in hierarchy.children}
                parents = {parent.chunk_id: parent for parent in hierarchy.parents}
                original_ranks = reference[qid]["original_candidate_ranks"]
                assert original_ranks == case["R1"]["candidate_ranks"]
                scorer.question = case["question"]
                scorer.original_child_texts = [children[row["chunk_id"]].text for row in case["candidates"]]
                original_source_spans = [[(children[row["chunk_id"]].char_start, children[row["chunk_id"]].char_end)]
                                         for row in case["candidates"]]
                index.meeting, index.question, index.children = mid, case["question"], hierarchy.children
                if qid in old_routes:
                    route = old_routes[qid]
                    assert route["meeting_id"] == mid
                    index.rows = route["dense"][:20]
                    expected_bm25 = [row["chunk_id"] for row in route["bm25"][:20]]
                else:
                    route = newest[qid]
                    assert route["meeting_id"] == mid and len(route["routes"]) == 1
                    index.rows = [{"chunk_id": cid, "rank": rank, "score": 0.0}
                                  for rank, cid in enumerate(route["routes"][0]["dense_ids"], 1)]
                    expected_bm25 = route["routes"][0]["bm25_ids"]
                baseline = None
                for arm, enabled, restoration in (("R1", False, False), ("linked", True, False), ("R1", False, True)):
                    settings = Settings(
                        _env_file=None, chunking_engine="v31", budget_parent_passages=True,
                        retrieval_fallback=False, standard_route_candidates=20, retrieval_candidates=20,
                        model_reranker="fused20", reranker_input="child", context_packing="parent",
                        retrieval_pipeline="standard", child_search_context=False, parent_dependency_overlap=False,
                        source_topic_refinement=False, dependency_protect_cut=False, dependency_return_expansion=False,
                        query_aspect_recall=False, aspect_coverage_selection=False, vector_exact=True,
                        linked_parent_selection=enabled, max_context_chars=6000,
                    )
                    service = RetrievalService(settings, index=index, reranker=scorer)
                    returned, trace = service.retrieve_hierarchy(
                        "linked-parent-service-validation", mid, hierarchy, case["question"], [], mode="hybrid",
                    )
                    service_calls += 1
                    expected = reference[qid]["arms"][arm]
                    assert trace["candidate_ranks"] == original_ranks, (qid, arm, "ranks")
                    assert trace["candidate_ids"] == [row["chunk_id"] for row in original_ranks]
                    assert trace["model_reranking"]["before"] == case["candidates"], (qid, arm, "frozen_pool")
                    assert trace["model_reranking"]["input_granularity"] == "original_child_text"
                    assert trace["model_reranking"]["input_source_spans"] == original_source_spans
                    assert trace["query_routes"][0]["bm25_ids"] == expected_bm25, (qid, arm, "bm25")
                    assert trace["query_routes"][0]["dense_ids"] == [row["chunk_id"] for row in index.rows], (qid, arm, "dense")
                    actual = score(case["gold_spans"], returned)
                    assert actual == expected["metrics"], (qid, arm, "context_metrics")
                    for field, value in expected["packing"].items():
                        assert trace[field] == value, (qid, arm, "packing", field)
                    assert ("linked_selection" in trace) is enabled
                    item_spans = [[(parents[children[row["chunk_id"]].parent_id].char_start,
                                    parents[children[row["chunk_id"]].parent_id].char_end)] for row in original_ranks]
                    gold = [(span["char_start"], span["char_end"]) for span in case["gold_spans"]]
                    assert ranked_metrics(gold, item_spans) == reference[qid]["fixed_parent_pool_metrics"], (qid, arm, "parent_metrics")
                    assert len(returned) <= 6 and sum(len(chunk.text) for chunk in returned) <= 6000
                    for chunk, selected in zip(returned, expected["packing"]["selected"], strict=True):
                        assert chunk.text == hierarchy.transcript[chunk.char_start:chunk.char_end]
                        assert len(selected["parent_ids"]) == 1
                        original_parent = parents[selected["parent_ids"][0]]
                        assert chunk == slice_chunk(original_parent, selected["char_start"], selected["char_end"]), (qid, arm, "source_metadata")
                    intervals = sorted((chunk.char_start, chunk.char_end) for chunk in returned)
                    assert all(left[1] <= right[0] for left, right in zip(intervals, intervals[1:], strict=False))
                    assert _hierarchy_digest(hierarchy) == hierarchy_digests[mid], (qid, arm, "hierarchy_mutation")
                    state = {
                        "candidate_ranks": trace["candidate_ranks"], "query_routes": trace["query_routes"],
                        "metrics": actual, "model_input_spans": trace["model_reranking"]["input_source_spans"],
                        "returned": [chunk.model_dump(mode="json") for chunk in returned],
                        "packing": {field: trace[field] for field in expected["packing"]},
                    }
                    if baseline is None:
                        baseline = state
                    if restoration:
                        assert state == baseline, (qid, "baseline_restore")
                        restorations.append({"question_id": qid, "restored_after": "linked"})
                    else:
                        records.append({"question_id": qid, "arm": arm, "group": case["group"],
                                        "candidate_model_input_return_trace_and_metrics_match": True,
                                        "metrics": actual})
    finally:
        cache.close()
    for name, expected in immutable_files.items():
        assert sha(Path(name)) == expected, ("source_or_cache_changed_after_validation", name)
    assert len(records) == 120 and len(restorations) == 60 and service_calls == model_score_calls == 180
    dump(output, {
        "status": "passed", "unique_service_checks": len(records), "baseline_restoration_checks": len(restorations),
        "total_service_calls": service_calls, "read_only_cache_hits": cache_hits,
        "model_score_calls_served_from_cache": model_score_calls, "model_inference_calls": 0,
        "network_calls": 0, "records": records, "restorations": restorations,
        "immutable_files_sha256": immutable_files, "hierarchy_digests": hierarchy_digests,
        "verification_code_sha256": sha(Path(__file__)), "live_integration_code_sha256": live_code_sha,
        "scope": "Real RetrievalService and BM25/RRF; frozen dense route IDs and read-only raw-child model scores. All 60 cases are used regression data.",
    })
    print({"unique_service_checks": len(records), "restorations": len(restorations), "cache_hits": cache_hits})


if __name__ == "__main__":
    main()
