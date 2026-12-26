"""Verify source-chain experiment through real service dispatch, offline and read-only."""

from __future__ import annotations

import json
import sqlite3
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from evaluate_cross_parent_context import ROOT, V3, load_inputs
from trace_dependency_experiment import dump, score, sha

from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.local_reranker import digest
from meeting_agent.retrieval_metrics import ranked_metrics


def _hierarchy_digest(hierarchy):
    return digest(json.dumps({
        "children": [child.model_dump(mode="json") for child in hierarchy.children],
        "parents": [parent.model_dump(mode="json") for parent in hierarchy.parents],
        "transcript": hierarchy.transcript,
        "config": asdict(hierarchy.config), "diagnostics": hierarchy.diagnostics,
    }, sort_keys=True, ensure_ascii=False))


def main():
    path = ROOT / "experiment"
    output = ROOT / "service-validation.json"
    if output.exists():
        raise FileExistsError("refusing to overwrite completed service validation")
    preregistration = json.loads((path / "preregistration.json").read_text())
    inference = json.loads((path / "inference/identity.json").read_text())
    assert json.loads((path / "inference/summary.json").read_text())["status"] == "completed"
    assert json.loads((path / "evaluation/summary.json").read_text())["status"] == "completed"
    frozen = preregistration["code_sha256"] | preregistration["input_sha256"]
    for name, expected in frozen.items():
        assert sha(Path(name)) == expected, ("frozen_input_changed_before_validation", name)
    assert preregistration["jobs_sha256"] == inference["jobs_sha256"] == sha(path / "jobs.json")
    for name, expected in preregistration["code_sha256"].items():
        assert sha(path / "source" / Path(name).name) == expected, ("snapshot_changed", name)

    cases, hierarchies = load_inputs()
    assert len(cases) == 60 and len({case["question_id"] for case in cases}) == 60
    evaluation_file = path / "evaluation/per_question.jsonl"
    reference = {row["question_id"]: row for row in map(json.loads, evaluation_file.read_text().splitlines())}
    assert set(reference) == {case["question_id"] for case in cases}
    old_route_file = Path("reports/retrieval-progression-v1/01-depth/routes.jsonl")
    old_routes = {row["question_id"]: row for row in map(json.loads, old_route_file.read_text().splitlines())}
    newest = {row["question_id"]: row for row in json.loads((V3 / "candidates.json").read_text())}
    cache_path = Path("runtime/cross-parent-context-v1/scores.sqlite")
    evidence_files = [evaluation_file, path / "inference/identity.json", path / "inference/scores.jsonl",
                      old_route_file, cache_path]
    immutable_files = frozen | {str(file): sha(file) for file in evidence_files}
    hierarchy_digests = {mid: _hierarchy_digest(hierarchy) for mid, hierarchy in hierarchies.items()}
    cache = sqlite3.connect(cache_path.resolve().as_uri() + "?mode=ro", uri=True)
    cache.execute("PRAGMA query_only=ON")
    cache_hits = 0
    service_calls = 0
    records, restorations = [], []

    class Scores:
        fingerprint = inference["fingerprint"]

        def score(self, question, texts):
            nonlocal cache_hits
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
            assert workspace == "source-context-service-validation"
            assert meeting == self.meeting and question == self.question
            assert kwargs == {"limit": 20, "exact": True}
            assert children is self.children
            return self.rows[:20]

    def no_network(*args, **kwargs):
        raise AssertionError("offline validation must not open network connections")

    index = Index()
    try:
        with ExitStack() as stack:
            stack.enter_context(patch("socket.create_connection", no_network))
            stack.enter_context(patch("socket.socket.connect", no_network))
            stack.enter_context(patch("socket.socket.connect_ex", no_network))
            for case in cases:
                qid, mid = case["question_id"], case["meeting_id"]
                hierarchy = hierarchies[mid]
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
                # Each new setting is followed by the raw-child baseline to
                # prove mode changes do not contaminate hierarchy or scorer input.
                sequence = [("R1", "child", False), ("within", "within_chain", False),
                            ("R1", "child", True), ("cross", "cross_chain", False),
                            ("R1", "child", True)]
                for arm, input_mode, restoration in sequence:
                    settings = Settings(
                        _env_file=None, chunking_engine="v31", budget_parent_passages=True,
                        retrieval_fallback=False, standard_route_candidates=20, retrieval_candidates=20,
                        model_reranker="fused20", reranker_input=input_mode, context_packing="parent",
                        retrieval_pipeline="standard", child_search_context=False, parent_dependency_overlap=False,
                        source_topic_refinement=False, dependency_protect_cut=False, dependency_return_expansion=False,
                        query_aspect_recall=False, aspect_coverage_selection=False, vector_exact=True,
                    )
                    service = RetrievalService(settings, index=index, reranker=Scores())
                    returned, trace = service.retrieve_hierarchy(
                        "source-context-service-validation", mid, hierarchy, case["question"], [], mode="hybrid",
                    )
                    service_calls += 1
                    expected = reference[qid]["arms"][arm]
                    assert trace["candidate_ranks"] == expected["candidate_ranks"], (qid, arm, "ranks")
                    assert trace["model_reranking"]["before"] == case["candidates"], (qid, arm, "frozen_pool")
                    assert trace["query_routes"][0]["bm25_ids"] == expected_bm25, (qid, arm, "bm25")
                    assert trace["query_routes"][0]["dense_ids"] == [row["chunk_id"] for row in index.rows], (qid, arm, "dense")
                    actual = score(case["gold_spans"], returned)
                    assert actual == expected["metrics"], (qid, arm, "context_metrics")
                    for field, value in expected["packing"].items():
                        assert trace[field] == value, (qid, arm, "packing", field)
                    by_id = {child.chunk_id: child for child in hierarchy.children}
                    item_spans = [[(parent.char_start, parent.char_end) for parent in hierarchy.parents
                                   if parent.char_start < by_id[row["chunk_id"]].char_end
                                   and by_id[row["chunk_id"]].char_start < parent.char_end]
                                  for row in trace["candidate_ranks"]]
                    gold = [(span["char_start"], span["char_end"]) for span in case["gold_spans"]]
                    assert ranked_metrics(gold, item_spans) == expected["parent_metrics"], (qid, arm, "parent_metrics")
                    assert all(chunk.text == hierarchy.transcript[chunk.char_start:chunk.char_end] for chunk in returned)
                    assert len(returned) <= 6 and sum(len(chunk.text) for chunk in returned) <= 6000
                    assert _hierarchy_digest(hierarchy) == hierarchy_digests[mid], (qid, arm, "hierarchy_mutation")
                    state = {"candidate_ranks": trace["candidate_ranks"], "metrics": actual,
                             "model_input_spans": trace["model_reranking"]["input_source_spans"]}
                    if baseline is None:
                        baseline = state
                    if restoration:
                        assert state == baseline, (qid, "baseline_restore")
                        restorations.append({"question_id": qid, "restored_after": "within" if len(restorations) % 2 == 0 else "cross"})
                    else:
                        records.append({"question_id": qid, "arm": arm, "mode": input_mode,
                                        "ranks_source_context_and_metrics_match": True})
    finally:
        cache.close()
    for name, expected in immutable_files.items():
        assert sha(Path(name)) == expected, ("source_or_cache_changed_after_validation", name)
    assert len(records) == 180 and len(restorations) == 120 and service_calls == 300
    dump(output, {
        "status": "passed", "unique_service_checks": len(records), "baseline_restoration_checks": len(restorations),
        "total_service_calls": service_calls, "read_only_cache_hits": cache_hits,
        "model_inference_calls": 0, "network_calls": 0, "records": records, "restorations": restorations,
        "immutable_files_sha256": immutable_files, "hierarchy_digests": hierarchy_digests,
        "verification_code_sha256": sha(Path(__file__)),
        "live_integration_code_sha256": {str(file): sha(file) for file in
            [Path("src/meeting_agent/model_reranking.py"), Path("src/meeting_agent/config.py"),
             Path("src/meeting_agent/hybrid_retrieval.py")]},
        "scope": "Real RetrievalService and BM25/RRF; frozen dense route IDs and read-only actual model scores. All60 cases are used regression data.",
    })
    print({"unique_service_checks": len(records), "restorations": len(restorations), "cache_hits": cache_hits})


if __name__ == "__main__":
    main()
