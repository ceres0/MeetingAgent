"""Independent MMR experiment over unchanged R1 candidates and stored source vectors."""

import json
from datetime import UTC, datetime
from pathlib import Path

from diagnose_chunking_context import CachedEmbedder
from retrieval_progression_common import STUDY, evaluate, load_sources
from trace_dependency_experiment import dump, sha

from meeting_agent.retrieval_experiments import diverse_order


def main():
    path = STUDY / "04-diversity"
    path.mkdir(parents=True, exist_ok=False)
    dump(
        path / "preregistration.json",
        {
            "at": datetime.now(UTC).isoformat(),
            "baseline": "R1 independently, no depth/facet/input combination",
            "policy": "MMR; relevance sigmoid(raw local reranker score); redundancy BGE cosine; lambda fixed .8",
            "protections": "no deletion; preserve all20; observed correction/withdrawal/confirmation role differences bypass similarity penalty",
            "code_sha256": sha(Path("src/meeting_agent/retrieval_experiments.py")),
        },
    )
    old = {
        r["question_id"]: r
        for r in map(
            json.loads,
            Path("reports/reranker-v1/evaluation/per_question.jsonl").read_text().splitlines(),
        )
    }
    profile = json.loads(Path("reports/chunking-budget-passages/frozen-profile.json").read_text())
    cache = CachedEmbedder(
        Path("runtime/chunking-evaluation/embedding-cache.db"),
        profile["embedding_identity"]["fingerprint"],
        1024,
    )
    cases, hs = load_sources()
    pools = {}
    diagnostics = []
    for c in cases:
        h = hs[c["meeting_id"]]
        by = {x.chunk_id: x for x in h.children}
        r1 = old[c["question_id"]]["arms"]["R1_fused20"]["candidate_ranks"]
        scores = {r["chunk_id"]: r["score"] for r in r1}
        ids = [r["chunk_id"] for r in c["candidates"]]
        vectors = dict(zip(ids, cache.embed([by[i].text for i in ids]), strict=True))
        ranked = diverse_order(c["candidates"], scores, by, vectors)
        assert {r["chunk_id"] for r in ranked} == set(ids)
        pools[c["question_id"]] = {"B0": c["candidates"], "R1": r1, "diverse": ranked}
        diagnostics.append(
            {
                "question_id": c["question_id"],
                "changed_positions": sum(
                    a["chunk_id"] != b["chunk_id"] for a, b in zip(r1, ranked, strict=True)
                ),
                "roles": [
                    {
                        "chunk_id": r["chunk_id"],
                        "role": r["relation_role"],
                        "redundancy": r["redundancy"],
                    }
                    for r in ranked
                ],
            }
        )
    dump(path / "diagnostics.json", diagnostics)
    dump(path / "embedding-cache.json", cache.identity())
    cache.close()
    dump(path / "pools.json", pools)
    evaluate(
        cases,
        hs,
        pools,
        path / "evaluation",
        baseline_arm="R1",
        metadata={"stage": "MMR", "lambda": 0.8, "new_model_calls": 0},
    )


if __name__ == "__main__":
    main()
