"""Verify real service rerank/packing against frozen results, optionally live Qdrant.

Live mode only queries existing vectors. Query embeddings and real cross-encoder
scores come from strict read-only caches. No index builds or answer calls.
"""

import argparse
import json
import sqlite3
from pathlib import Path

from diagnose_chunking_context import CachedEmbedder
from trace_dependency_experiment import dump, score, sha

from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.local_reranker import digest
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.schemas import Chunk
from meeting_agent.vector_index import QdrantIndex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    base = Path("reports/dependency-repair-v1/b0-replay")
    experiment = Path("reports/reranker-v1")
    reference = {
        r["question_id"]: r
        for r in map(
            json.loads, (experiment / "evaluation/per_question.jsonl").read_text().splitlines()
        )
    }
    identity = json.loads((experiment / "inference/identity.json").read_text())
    cache = sqlite3.connect(
        Path("runtime/reranker-scores.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    )

    class Scores:
        fingerprint = identity["fingerprint"]

        def score(self, q, texts):
            result = []
            for t in texts:
                row = cache.execute(
                    "SELECT score,tokens FROM scores WHERE fingerprint=? AND query_hash=? AND text_hash=?",
                    (self.fingerprint, digest(q), digest(t)),
                ).fetchone()
                if row is None:
                    raise ValueError("exact real reranker cache miss")
                result.append({"score": row[0], "pair_tokens": row[1], "cached": True})
            return result

    class RecordedIndex:
        calls = 0

        def search(self, workspace, mid, children, question, **kwargs):
            self.calls += 1
            return [{"chunk_id": c, "rank": i + 1, "score": None} for i, c in enumerate(self.ids)]

    workspaces = {}
    for group, file in [("regression", "regression.json"), ("used_validation", "holdout.json")]:
        original = json.loads((Path("reports/chunking-budget-passages") / file).read_text())
        workspaces[group] = original["workspace_id"]
    vectors = None
    if args.live:
        profile = json.loads(
            Path("reports/chunking-budget-passages/frozen-profile.json").read_text()
        )
        vectors = CachedEmbedder(
            Path("runtime/chunking-evaluation/embedding-cache.db"),
            profile["embedding_identity"]["fingerprint"],
            1024,
        )

        class Embedder:
            def fingerprint(self):
                return profile["embedding_identity"]["fingerprint"]

            def embed(self, texts):
                return vectors.embed(texts)

        # Preserve original SQLite metadata; constructor checks run against a copy.
        source = sqlite3.connect(
            Path("runtime/chunking-evaluation/vector-index.db").resolve().as_uri() + "?mode=ro",
            uri=True,
        )
        target = sqlite3.connect(args.output / "vector-index-copy.db")
        source.backup(target)
        source.close()
        target.close()

        class ReadOnlyIndex(QdrantIndex):
            calls = 0

            def build(self, *args, **kwargs):
                raise AssertionError("index writes forbidden")

            def _request(self, method, suffix, **kwargs):
                if method != "GET" and not (
                    method == "POST" and suffix in ("/points/query", "/points/count")
                ):
                    raise AssertionError("non-read-only Qdrant request")
                self.calls += 1
                return super()._request(method, suffix, **kwargs)

        index = ReadOnlyIndex(
            "http://127.0.0.1:6333",
            "meeting_chunks_bge_m3",
            Embedder(),
            args.output / "vector-index-copy.db",
        )
    else:
        index = RecordedIndex()
    services = {
        arm: RetrievalService(
            Settings(
                _env_file=None,
                chunking_engine="v31",
                budget_parent_passages=True,
                model_reranker=mode,
                retrieval_fallback=False,
                retrieval_pipeline="standard",
                context_packing="parent",
                dependency_protect_cut=False,
                dependency_return_expansion=False,
                child_search_context=False,
                parent_dependency_overlap=False,
            ),
            index=index,
            reranker=Scores(),
        )
        for arm, mode in [
            ("B0", "none"),
            ("R1_fused20", "fused20"),
            ("R2_route_union", "route_union"),
        ]
    }
    checks = []
    with (args.output / "checks.jsonl").open("x") as out:
        for line in (base / "cases.jsonl").read_text().splitlines():
            c = json.loads(line)
            raw = json.loads((base / "hierarchies" / f"{c['meeting_id']}.json").read_text())
            h = ChunkHierarchy(
                children=[Chunk.model_validate(v) for v in raw["children"]],
                parents=[Chunk.model_validate(v) for v in raw["parents"]],
                transcript=raw["transcript"],
                config=RefinedSemanticChunkingConfig(**raw["config"]),
                diagnostics=raw["diagnostics"],
            )
            if not args.live:
                index.ids = c["routes"][0]["dense_ids"]
            for arm, service in services.items():
                result, trace = service.retrieve_hierarchy(
                    workspaces[c["group"]], c["meeting_id"], h, c["question"], [], mode="hybrid"
                )
                assert trace["query_routes"][0]["dense_ids"] == c["routes"][0]["dense_ids"], c[
                    "question_id"
                ]
                assert trace["query_routes"][0]["bm25_ids"] == c["routes"][0]["bm25_ids"]
                assert (
                    trace["candidate_ranks"]
                    == reference[c["question_id"]]["arms"][arm]["candidate_ranks"]
                )
                assert (
                    score(c["gold_spans"], result)
                    == reference[c["question_id"]]["arms"][arm]["metrics"]
                )
                row = {
                    "question_id": c["question_id"],
                    "arm": arm,
                    "routes_match": True,
                    "ranks_match": True,
                    "context_and_score_match": True,
                }
                checks.append(row)
                out.write(json.dumps(row) + "\n")
                out.flush()
            print(c["question_id"], "all modes match", flush=True)
    dump(
        args.output / "summary.json",
        {
            "status": "passed",
            "case_arm_checks": len(checks),
            "live_qdrant": args.live,
            "index_calls": index.calls,
            "index_writes": 0,
            "new_embedding_forwards": 0,
            "new_reranker_forwards": 0,
            "reference_sha256": sha(experiment / "evaluation/per_question.jsonl"),
        },
    )
    if args.live:
        index.close()
        vectors.close()
    cache.close()


if __name__ == "__main__":
    main()
