"""Replay actual service dispatch from frozen live routes and real score cache."""

import json
import sqlite3
from pathlib import Path

from retrieval_progression_common import load_sources
from trace_dependency_experiment import dump, score

from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.local_reranker import digest


def main():
    root = Path("reports/aspect-recall-v1")
    cases, hs = load_sources()
    routes = {
        r["question_id"]: r
        for r in map(json.loads, (root / "recall/routes.jsonl").read_text().splitlines())
    }
    expected = {
        r["question_id"]: r
        for r in map(json.loads, (root / "evaluation/per_question.jsonl").read_text().splitlines())
    }
    identity = json.loads((root / "inference/identity.json").read_text())
    db = sqlite3.connect(
        Path("runtime/aspect-recall-v1/reranker-scores.sqlite").resolve().as_uri() + "?mode=ro",
        uri=True,
    )

    class Scorer:
        fingerprint = identity["fingerprint"]

        def score(self, q, texts):
            result = []
            for text in texts:
                row = db.execute(
                    "SELECT score,tokens FROM scores WHERE fingerprint=? AND query_hash=? AND text_hash=?",
                    (self.fingerprint, digest(q), digest(text)),
                ).fetchone()
                assert row is not None
                result.append({"score": row[0], "pair_tokens": row[1], "cached": True})
            return result

    class Index:
        def search(self, workspace, mid, children, q, **kw):
            assert mid == self.mid
            return self.routes[q]

    checks = 0
    for c in cases:
        index = Index()
        index.mid = c["meeting_id"]
        index.routes = {
            c["question"]: [
                {"chunk_id": x, "rank": i + 1} for i, x in enumerate(c["routes"][0]["dense_ids"])
            ]
        }
        index.routes.update(
            {r["query"]: r["dense"] for r in routes[c["question_id"]]["new_routes"]}
        )
        for name in ("B0", "R1", "aspect_recall", "aspect_selection"):
            settings = Settings(
                _env_file=None,
                chunking_engine="v31",
                budget_parent_passages=True,
                retrieval_fallback=False,
                model_reranker="none" if name == "B0" else "fused20",
                query_aspect_recall=name == "aspect_recall",
                aspect_coverage_selection=name == "aspect_selection",
            )
            service = RetrievalService(settings, index=index, reranker=Scorer())
            result, trace = service.retrieve_hierarchy(
                "source-verified",
                c["meeting_id"],
                hs[c["meeting_id"]],
                c["question"],
                [],
                mode="hybrid",
            )
            ref = expected[c["question_id"]]["arms"][name]
            assert trace["candidate_ranks"] == ref["candidate_ranks"], (c["question_id"], name)
            assert score(c["gold_spans"], result) == ref["final"], (c["question_id"], name)
            checks += 1
    db.close()
    dump(
        root / "service-verification.json",
        {
            "status": "passed",
            "case_arm_checks": checks,
            "scope": "actual service using frozen real live-route outputs and local cross-encoder scores, no new model calls",
        },
    )
    print(checks, "service matches")


if __name__ == "__main__":
    main()
