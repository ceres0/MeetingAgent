"""One final source-separated B0/R1 validation after implementation/profile freeze."""

import argparse
import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from trace_dependency_experiment import dump, score, sha

from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import _load_dataset
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.local_reranker import digest, rank_by_scores
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.retrieval import chunk_transcript
from meeting_agent.schemas import Chunk

ROOT = Path("reports/aspect-recall-v1")
DATA = Path("data/local/meeting-corpus/evaluation/retrieval-next-holdout-v3.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "evaluate"])
    args = parser.parse_args()
    profile = json.loads((ROOT / "final-profile.json").read_text())
    assert profile["selected"] == "R1"
    for name, digest_ in profile["code_sha256"].items():
        assert sha(Path(name)) == digest_, name
    dataset, digest_ = _load_dataset(DATA)
    selection = json.loads(
        Path(
            "data/local/meeting-corpus/evaluation/retrieval-next-holdout-v3.selection.json"
        ).read_text()
    )
    assert {m["meeting_id"] for m in dataset["meetings"]} == {
        r["record_id"] for r in selection["selected"]
    }
    for m in dataset["meetings"]:
        assert m["transcript_sha256"] == next(
            r["transcript_sha256"]
            for r in selection["selected"]
            if r["record_id"] == m["meeting_id"]
        )
    base = ROOT / "new-source"
    if args.action == "build":
        base.mkdir(exist_ok=False)
        (base / "hierarchies").mkdir()
        dump(
            base / "preregistration.json",
            {
                "started_at": datetime.now(UTC).isoformat(),
                "dataset_sha256": digest_,
                "profile_sha256": sha(ROOT / "final-profile.json"),
                "arms": ["B0", "R1"],
                "new_collection": "meeting_chunks_aspect_holdout_v3",
                "gold": "agent-authored/source-checked, not human verified",
                "budget_chars": 6000,
                "top_k": 6,
            },
        )
        settings = Settings(
            _env_file=None,
            chunking_profile=Path("reports/chunking-boundaries-v31/selection.json"),
            chunking_backend="embedding",
            budget_parent_passages=True,
            retrieval_fallback=False,
            retrieval_structure="parent_child",
            retrieval_pipeline="standard",
            context_packing="parent",
            retrieval_candidates=20,
            standard_route_candidates=20,
            max_context_chars=6000,
            model_reranker="none",
            reranker_input="child",
            query_aspect_recall=False,
            aspect_coverage_selection=False,
            child_search_context=False,
            parent_dependency_overlap=False,
            source_topic_refinement=False,
            dependency_protect_cut=False,
            dependency_return_expansion=False,
            data_dir=Path("runtime/aspect-holdout-v3"),
            qdrant_collection="meeting_chunks_aspect_holdout_v3",
        )
        service = RetrievalService(settings)
        selected_config = json.loads(
            Path("reports/chunking-boundaries-v31/selection.json").read_text()
        )["winner_config"]["config"]
        assert asdict(service.chunking_config()) == selected_config
        expected = json.loads(
            Path("reports/chunking-budget-passages/frozen-profile.json").read_text()
        )["embedding_identity"]["fingerprint"]
        assert service.embedder.fingerprint() == expected
        hs = {}
        jobs = []
        rows = []
        workspace = "aspect-holdout-v3-" + digest_[:16]
        for m in dataset["meetings"]:
            mid = m["meeting_id"]
            h = service.prepare_hierarchy(workspace, mid, chunk_transcript(mid, m["transcript"]))
            index = service.index.build(workspace, mid, h.children)
            hs[mid] = h
            dump(
                base / "hierarchies" / f"{mid}.json",
                {
                    "meeting_id": mid,
                    "transcript": h.transcript,
                    "children": [c.model_dump(mode="json") for c in h.children],
                    "parents": [p.model_dump(mode="json") for p in h.parents],
                    "config": asdict(h.config),
                    "diagnostics": h.diagnostics,
                    "index": index,
                },
            )
            print(mid, "new isolated index ready", flush=True)
        for c in dataset["cases"]:
            h = hs[c["meeting_id"]]
            context, trace = service.retrieve_hierarchy(
                workspace, c["meeting_id"], h, c["question"], [], mode="hybrid"
            )
            rows.append(
                {
                    "question_id": c["case_id"],
                    "meeting_id": c["meeting_id"],
                    "candidates": trace["candidate_ranks"],
                    "routes": trace["query_routes"],
                    "B0_context": [r.model_dump(mode="json") for r in context],
                }
            )
            by = {x.chunk_id: x for x in h.children}
            jobs.append(
                {
                    "question_id": c["case_id"],
                    "query": c["question"],
                    "documents": [
                        {"chunk_id": r["chunk_id"], "text": by[r["chunk_id"]].text}
                        for r in trace["candidate_ranks"]
                    ],
                }
            )
        dump(base / "candidates.json", rows)
        dump(
            base / "jobs.json",
            {"jobs": jobs, "scope": "original query and source child only, no gold"},
        )
        dump(
            base / "build-complete.json",
            {
                "status": "completed",
                "workspace": workspace,
                "dataset_sha256": digest_,
                "identity": service.embedder.info(),
            },
        )
        service.close()
    else:
        assert json.loads((base / "inference/summary.json").read_text())["status"] == "completed"
        identity = json.loads((base / "inference/identity.json").read_text())
        assert identity["jobs_sha256"] == sha(base / "jobs.json")
        raw = {
            r["question_id"]: r
            for r in map(json.loads, (base / "inference/scores.jsonl").read_text().splitlines())
        }
        candidates = {
            r["question_id"]: r for r in json.loads((base / "candidates.json").read_text())
        }
        output = base / "evaluation"
        output.mkdir(exist_ok=False)
        records = []
        for c in dataset["cases"]:
            data = json.loads((base / "hierarchies" / f"{c['meeting_id']}.json").read_text())
            h = ChunkHierarchy(
                children=[Chunk.model_validate(x) for x in data["children"]],
                parents=[Chunk.model_validate(x) for x in data["parents"]],
                transcript=data["transcript"],
                config=RefinedSemanticChunkingConfig(**data["config"]),
                diagnostics=data["diagnostics"],
            )
            row = candidates[c["case_id"]]
            by = {x.chunk_id: x for x in h.children}
            r = raw[c["case_id"]]
            assert r["query_sha256"] == digest(c["question"])
            for v in r["pairs"]:
                assert v["text_sha256"] == digest(by[v["chunk_id"]].text)
            ranks = {
                "B0": row["candidates"],
                "R1": rank_by_scores(
                    row["candidates"], {v["chunk_id"]: v["score"] for v in r["pairs"]}
                ),
            }
            arms = {}
            for arm, pool in ranks.items():
                result, trace = pack_parent_context(h, pool, c["question"])
                if arm == "B0":
                    assert result == [Chunk.model_validate(x) for x in row["B0_context"]]
                arms[arm] = {
                    "metrics": score(c["expected"]["gold_spans"], result),
                    "candidate_ranks": pool,
                    "packing": trace,
                }
            records.append(
                {
                    "question_id": c["case_id"],
                    "meeting_id": c["meeting_id"],
                    "answerable": bool(c["expected"]["gold_spans"]),
                    "arms": arms,
                }
            )
        with (output / "per_question.jsonl").open("x") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        positive = [r for r in records if r["answerable"]]
        summary = {
            arm: {
                "complete": sum(r["arms"][arm]["metrics"]["complete"] for r in positive),
                "answerable": len(positive),
                "macro_span_recall": mean(
                    r["arms"][arm]["metrics"]["span_recall"] for r in positive
                ),
                "mean_chars": mean(r["arms"][arm]["metrics"]["chars"] for r in positive),
                "wins": [
                    r["question_id"]
                    for r in positive
                    if r["arms"][arm]["metrics"]["complete"]
                    and not r["arms"]["B0"]["metrics"]["complete"]
                ],
                "losses": [
                    r["question_id"]
                    for r in positive
                    if not r["arms"][arm]["metrics"]["complete"]
                    and r["arms"]["B0"]["metrics"]["complete"]
                ],
            }
            for arm in ("B0", "R1")
        }
        dump(
            output / "summary.json",
            {
                "status": "completed",
                "dataset_sha256": digest_,
                "profile_sha256": sha(ROOT / "final-profile.json"),
                "arms": summary,
                "limitations": "single-agent source-checked questions after profile freeze; no human blind labels;8 answerable cases; no tuning allowed after results",
            },
        )
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
