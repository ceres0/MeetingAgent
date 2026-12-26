"""Independent route-depth and fusion-limit ablations over frozen B0 chunks."""

import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

from diagnose_chunking_context import CachedEmbedder
from retrieval_progression_common import BASE, STUDY, evaluate, load_sources
from trace_dependency_experiment import dump, sha

from meeting_agent.hybrid_retrieval import lexical_ranking, rrf
from meeting_agent.vector_index import QdrantIndex


def main():
    output = STUDY / "01-depth"
    output.mkdir(parents=True, exist_ok=False)
    cases, hs = load_sources()
    dump(
        output / "preregistration.json",
        {
            "created_at": datetime.now(UTC).isoformat(),
            "baseline_sha256": sha(BASE / "cases.jsonl"),
            "arms": {
                "B0": "routes20→RRF20",
                "fusion40": "same routes20→RRF40",
                "routes40": "routes40→RRF20",
            },
            "unchanged": "B0 segmentation, question, model, packer,6000chars/6units; no cross encoder",
            "script_sha256": sha(__file__),
        },
    )
    profile = json.loads(Path("reports/chunking-budget-passages/frozen-profile.json").read_text())
    cache = CachedEmbedder(
        Path("runtime/chunking-evaluation/embedding-cache.db"),
        profile["embedding_identity"]["fingerprint"],
        1024,
    )

    class Embedder:
        def fingerprint(self):
            return profile["embedding_identity"]["fingerprint"]

        def embed(self, texts):
            return cache.embed(texts)

    source = sqlite3.connect(
        Path("runtime/chunking-evaluation/vector-index.db").resolve().as_uri() + "?mode=ro",
        uri=True,
    )
    target = sqlite3.connect(output / "index-copy.db")
    source.backup(target)
    source.close()
    target.close()

    class ReadOnlyIndex(QdrantIndex):
        def build(self, *args, **kwargs):
            raise AssertionError("index writes forbidden")

        def _request(self, method, suffix, **kwargs):
            if method != "GET" and not (
                method == "POST" and suffix in ("/points/query", "/points/count")
            ):
                raise AssertionError("not a query")
            return super()._request(method, suffix, **kwargs)

    index = ReadOnlyIndex(
        "http://127.0.0.1:6333", "meeting_chunks_bge_m3", Embedder(), output / "index-copy.db"
    )
    workspaces = {
        g: json.loads(Path("reports/chunking-budget-passages", f).read_text())["workspace_id"]
        for g, f in [("regression", "regression.json"), ("used_validation", "holdout.json")]
    }
    pools = {}
    routes = []
    with (output / "routes.jsonl").open("x") as f:
        for c in cases:
            h = hs[c["meeting_id"]]
            start = time.perf_counter()
            left = lexical_ranking(h.children, c["question"], 40)
            right = index.search(
                workspaces[c["group"]],
                c["meeting_id"],
                h.children,
                c["question"],
                limit=40,
                exact=True,
            )
            assert [r["chunk_id"] for r in left[:20]] == c["routes"][0]["bm25_ids"]
            assert [r["chunk_id"] for r in right[:20]] == c["routes"][0]["dense_ids"]

            def fused(a, b, n):
                return rrf([rrf([a], limit=40), rrf([b], limit=40)], limit=n)

            old = fused(left[:20], right[:20], 20)
            assert old == c["candidates"]
            pools[c["question_id"]] = {
                "B0": old,
                "fusion40": fused(left[:20], right[:20], 40),
                "routes40": fused(left, right, 20),
            }
            row = {
                "question_id": c["question_id"],
                "meeting_id": c["meeting_id"],
                "bm25": left,
                "dense": right,
                "union40": fused(left, right, 80),
                "elapsed_ms": (time.perf_counter() - start) * 1000,
            }
            routes.append(row)
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(c["question_id"], "40-deep read-only search verified", flush=True)
    index.close()
    cache.close()
    dump(output / "pools.json", pools)
    evaluate(
        cases,
        hs,
        pools,
        output / "evaluation",
        baseline_arm="B0",
        metadata={"stage": "depth", "queries": 48, "index_writes": 0, "new_embeddings": 0},
    )


if __name__ == "__main__":
    main()
