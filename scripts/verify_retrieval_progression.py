"""Verify stage scores/source contracts and real service dispatch using frozen routes."""

import json
import sqlite3
from pathlib import Path

from retrieval_progression_common import STUDY, load_sources
from trace_dependency_experiment import dump, score, sha

from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.local_reranker import digest


def main():
    cases, hs = load_sources()
    scored_pairs = 0
    for stage in ("02-facets", "03-inputs"):
        path = STUDY / stage
        pre = json.loads((path / "preregistration.json").read_text())
        jobs = {j["question_id"]: j for j in json.loads((path / "jobs.json").read_text())["jobs"]}
        identity = json.loads((path / "inference/identity.json").read_text())
        assert identity["jobs_sha256"] == pre["jobs_sha256"] == sha(path / "jobs.json")
        for row in map(json.loads, (path / "inference/scores.jsonl").read_text().splitlines()):
            job = jobs[row["question_id"]]
            docs = {d["chunk_id"]: d["text"] for d in job["documents"]}
            assert row["query_sha256"] == digest(job["query"])
            assert {p["chunk_id"] for p in row["pairs"]} == set(docs)
            for p in row["pairs"]:
                assert digest(docs[p["chunk_id"]]) == p["text_sha256"]
                assert p["pair_tokens"] <= identity["identity"]["max_pair_tokens"]
                scored_pairs += 1
    routes = {
        r["question_id"]: r
        for r in map(json.loads, (STUDY / "01-depth/routes.jsonl").read_text().splitlines())
    }
    db = sqlite3.connect(
        Path("runtime/progression-reranker-scores.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    )
    identity = json.loads((STUDY / "03-inputs/inference/identity.json").read_text())

    class Scores:
        fingerprint = identity["fingerprint"]

        def score(self, q, texts):
            output = []
            for text in texts:
                row = db.execute(
                    "SELECT score,tokens FROM scores WHERE fingerprint=? AND query_hash=? AND text_hash=?",
                    (self.fingerprint, digest(q), digest(text)),
                ).fetchone()
                if row is None:
                    raise ValueError("uncached input")
                output.append({"score": row[0], "pair_tokens": row[1], "cached": True})
            return output

    class Index:
        def search(self, workspace, mid, children, q, **kw):
            assert mid == self.mid and q == self.question
            return self.rows[: kw["limit"]]

    index = Index()
    checks = []
    depth = {
        r["question_id"]: r
        for r in map(
            json.loads, (STUDY / "01-depth/evaluation/per_question.jsonl").read_text().splitlines()
        )
    }
    inputs = {
        r["question_id"]: r
        for r in map(
            json.loads, (STUDY / "03-inputs/evaluation/per_question.jsonl").read_text().splitlines()
        )
    }
    for c in cases:
        index.mid = c["meeting_id"]
        index.question = c["question"]
        index.rows = routes[c["question_id"]]["dense"]
        h = hs[c["meeting_id"]]
        variants = [
            ("B0", 20, 20, "none", "child"),
            ("fusion40", 20, 40, "none", "child"),
            ("routes40", 40, 20, "none", "child"),
            ("R1", 20, 20, "fused20", "child"),
            ("context", 20, 20, "fused20", "context"),
            ("parent", 20, 20, "fused20", "parent"),
        ]
        for name, route, final, model, input_mode in variants:
            settings = Settings(
                _env_file=None,
                chunking_engine="v31",
                budget_parent_passages=True,
                retrieval_fallback=False,
                standard_route_candidates=route,
                retrieval_candidates=final,
                model_reranker=model,
                reranker_input=input_mode,
                context_packing="parent",
                retrieval_pipeline="standard",
                child_search_context=False,
                parent_dependency_overlap=False,
                source_topic_refinement=False,
                dependency_protect_cut=False,
                dependency_return_expansion=False,
            )
            service = RetrievalService(settings, index=index, reranker=Scores())
            returned, trace = service.retrieve_hierarchy(
                "verified-source", c["meeting_id"], h, c["question"], [], mode="hybrid"
            )
            expected = (depth if name in ("B0", "fusion40", "routes40") else inputs)[
                c["question_id"]
            ]["arms"][name]
            assert trace["candidate_ranks"] == expected["candidate_ranks"], (c["question_id"], name)
            assert score(c["gold_spans"], returned) == expected["final"], (c["question_id"], name)
            checks.append(
                {"question_id": c["question_id"], "variant": name, "ranks_and_context_match": True}
            )
    db.close()
    dump(
        STUDY / "service-validation.json",
        {
            "status": "passed",
            "scored_input_pairs_verified": scored_pairs,
            "service_checks": len(checks),
            "records": checks,
            "network_calls": 0,
            "scope": "real service using frozen live route outputs and exact local model score cache; no new held-out test",
        },
    )
    print({"input_pairs": scored_pairs, "service_checks": len(checks)})


if __name__ == "__main__":
    main()
