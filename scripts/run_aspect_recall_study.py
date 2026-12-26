"""Question-aspect live recall; gold is used only after rankings are frozen."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from retrieval_progression_common import load_sources
from trace_dependency_experiment import dump, sha

from meeting_agent.aspect_recall import aspect_queries
from meeting_agent.embeddings import OllamaEmbedder
from meeting_agent.hybrid_retrieval import lexical_ranking, rrf
from meeting_agent.vector_index import QdrantIndex

ROOT = Path("reports/aspect-recall-v1")


def main():
    path = ROOT / "recall"
    path.mkdir(parents=True, exist_ok=False)
    cases, hs = load_sources()
    metadata = {
        "frozen_at": datetime.now(UTC).isoformat(),
        "policy": "original query plus explicit question-only aspects; anaphoric aspects retain first-clause context",
        "fusion": "within each modality weighted RRF original weight1; facets share total weight1; each modality top20, final Hybrid20",
        "rerank": "unchanged original-query cross encoder on final20, separate later score stage",
        "fixed": "B0 hierarchy,6000chars,6returns,models unchanged",
        "code_sha256": sha(Path("src/meeting_agent/aspect_recall.py")),
        "source_selection_sha256": sha(
            Path("data/local/meeting-corpus/evaluation/retrieval-next-holdout-v3.selection.json")
        ),
    }
    dump(path / "preregistration.json", metadata)
    embed = OllamaEmbedder(
        "http://127.0.0.1:11434",
        "bge-m3",
        dimension=1024,
        num_gpu=0,
        cache_path=Path("runtime/aspect-recall-v1/embedding-cache.db"),
        timeout=120,
    )
    expected = json.loads(Path("reports/chunking-budget-passages/frozen-profile.json").read_text())[
        "embedding_identity"
    ]["fingerprint"]
    assert embed.fingerprint() == expected
    source = sqlite3.connect(
        Path("runtime/chunking-evaluation/vector-index.db").resolve().as_uri() + "?mode=ro",
        uri=True,
    )
    target = sqlite3.connect(path / "index-copy.db")
    source.backup(target)
    source.close()
    target.close()

    class Index(QdrantIndex):
        def build(self, *args, **kwargs):
            raise AssertionError("no old index writes")

        def _request(self, method, suffix, **kw):
            if method != "GET" and not (
                method == "POST" and suffix in ("/points/query", "/points/count")
            ):
                raise AssertionError("read only")
            return super()._request(method, suffix, **kw)

    index = Index("http://127.0.0.1:6333", "meeting_chunks_bge_m3", embed, path / "index-copy.db")
    workspaces = {
        g: json.loads(Path("reports/chunking-budget-passages", f).read_text())["workspace_id"]
        for g, f in [("regression", "regression.json"), ("used_validation", "holdout.json")]
    }
    pools = {}
    jobs = []
    mapping = {}
    with (path / "routes.jsonl").open("x") as out:
        for c in cases:
            h = hs[c["meeting_id"]]
            by = {x.chunk_id: x for x in h.children}
            facets = aspect_queries(c["question"])
            left = [[{"chunk_id": i} for i in c["routes"][0]["bm25_ids"]]]
            right = [[{"chunk_id": i} for i in c["routes"][0]["dense_ids"]]]
            routes = []
            for query in facets:
                a = lexical_ranking(h.children, query, 20)
                b = index.search(
                    workspaces[c["group"]], c["meeting_id"], h.children, query, limit=20, exact=True
                )
                left.append(a)
                right.append(b)
                routes.append({"query": query, "bm25": a, "dense": b})
            weights = [1.0] + ([1 / len(facets)] * len(facets) if facets else [])
            ranked = rrf([rrf(left, weights=weights), rrf(right, weights=weights)])
            pools[c["question_id"]] = ranked
            qid = c["question_id"]
            jobs.append(
                {
                    "question_id": qid + ":recall",
                    "query": c["question"],
                    "documents": [
                        {"chunk_id": r["chunk_id"], "text": by[r["chunk_id"]].text} for r in ranked
                    ],
                }
            )
            mapping[qid] = {"recall_job": qid + ":recall", "selection_jobs": [], "facets": facets}
            for i, query in enumerate(facets):
                jid = qid + ":select:" + str(i)
                mapping[qid]["selection_jobs"].append(jid)
                jobs.append(
                    {
                        "question_id": jid,
                        "query": query,
                        "documents": [
                            {"chunk_id": r["chunk_id"], "text": by[r["chunk_id"]].text}
                            for r in c["candidates"]
                        ],
                    }
                )
            out.write(
                json.dumps(
                    {
                        "question_id": qid,
                        "new_routes": routes,
                        "weights": weights,
                        "fused20": ranked,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            out.flush()
            print(qid, "new aspect routes", len(facets), flush=True)
    dump(path / "pools.json", pools)
    dump(path / "jobs.json", {"jobs": jobs, "scope": "no gold or facts provided to models"})
    dump(path / "mapping.json", mapping)
    dump(path / "embedding-identity.json", embed.info())
    index.close()
    embed.close()


if __name__ == "__main__":
    main()
