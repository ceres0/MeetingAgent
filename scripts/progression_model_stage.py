"""Prepare/evaluate isolated facet or reranker-input experiments; never sends gold to models."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from retrieval_progression_common import STUDY, evaluate, load_sources
from trace_dependency_experiment import dump, sha

from meeting_agent.chunk_context import enrich_child_context
from meeting_agent.local_reranker import rank_by_scores
from meeting_agent.retrieval_experiments import balanced_facet_order, question_facets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["facets", "inputs"])
    parser.add_argument("action", choices=["prepare", "evaluate"])
    args = parser.parse_args()
    path = STUDY / ("02-facets" if args.stage == "facets" else "03-inputs")
    cases, hs = load_sources()
    old = {
        r["question_id"]: r
        for r in map(
            json.loads,
            Path("reports/reranker-v1/evaluation/per_question.jsonl").read_text().splitlines(),
        )
    }
    if args.action == "prepare":
        path.mkdir(parents=True, exist_ok=False)
        jobs = []
        mapping = {}
        diagnostics = []
        for c in cases:
            h = hs[c["meeting_id"]]
            by = {x.chunk_id: x for x in h.children}
            ids = [r["chunk_id"] for r in c["candidates"]]
            if args.stage == "facets":
                queries = question_facets(c["question"])
                mapping[c["question_id"]] = {"queries": queries, "job_ids": []}
                for i, q in enumerate(queries):
                    jid = c["question_id"] + ":facet:" + str(i)
                    mapping[c["question_id"]]["job_ids"].append(jid)
                    jobs.append(
                        {
                            "question_id": jid,
                            "query": q,
                            "documents": [{"chunk_id": key, "text": by[key].text} for key in ids],
                        }
                    )
            else:
                enriched, diag = enrich_child_context(h, max_context_chars=400)
                indexed = {x.chunk_id: x for x in enriched.children}
                parents = {p.chunk_id: p for p in h.parents}
                mapping[c["question_id"]] = {}
                for kind in ("context", "parent"):
                    jid = c["question_id"] + ":input:" + kind
                    mapping[c["question_id"]][kind] = jid
                    docs = [
                        {
                            "chunk_id": key,
                            "text": (indexed[key].search_text or indexed[key].text)
                            if kind == "context"
                            else parents[by[key].parent_id].text,
                        }
                        for key in ids
                    ]
                    jobs.append({"question_id": jid, "query": c["question"], "documents": docs})
                diagnostics.append(
                    {
                        "question_id": c["question_id"],
                        "context_changed_candidates": sum(
                            indexed[i].search_text is not None for i in ids
                        ),
                        "context_policy": diag,
                        "source_contexts": [
                            {
                                "chunk_id": i,
                                "body_span": [by[i].char_start, by[i].char_end],
                                "context_spans": [
                                    s.model_dump() for s in indexed[i].search_context_spans
                                ],
                            }
                            for i in ids
                            if indexed[i].search_text is not None
                        ],
                    }
                )
        dump(
            path / "jobs.json", {"jobs": jobs, "scope": "source-only, no reference answer or gold"}
        )
        dump(path / "mapping.json", mapping)
        dump(path / "diagnostics.json", diagnostics)
        dump(
            path / "preregistration.json",
            {
                "at": datetime.now(UTC).isoformat(),
                "stage": args.stage,
                "baseline": "R1 fused20, independently reset from depth experiments",
                "jobs_sha256": sha(path / "jobs.json"),
                "policy": "round-robin question facets, full question preserved, no parent novelty penalty"
                if args.stage == "facets"
                else "separate context400 and whole-parent input; candidate IDs and final source-parent mapping unchanged",
                "model_manifest_sha256": sha(Path("reports/reranker-v1/model-manifest.json")),
                "code_sha256": {
                    n: sha(Path(n))
                    for n in [
                        "src/meeting_agent/retrieval_experiments.py",
                        "scripts/progression_model_stage.py",
                    ]
                },
            },
        )
        print(
            {
                "stage": args.stage,
                "jobs": len(jobs),
                "pairs": sum(len(j["documents"]) for j in jobs),
            },
            flush=True,
        )
    else:
        assert json.loads((path / "inference/summary.json").read_text())["status"] == "completed"
        scores = {
            r["question_id"]: r
            for r in map(json.loads, (path / "inference/scores.jsonl").read_text().splitlines())
        }
        mapping = json.loads((path / "mapping.json").read_text())
        pools = {}
        for c in cases:
            qid = c["question_id"]
            r1 = old[qid]["arms"]["R1_fused20"]["candidate_ranks"]
            pools[qid] = {"B0": c["candidates"], "R1": r1}
            if args.stage == "facets":
                values = [
                    {s["chunk_id"]: s["score"] for s in scores[jid]["pairs"]}
                    for jid in mapping[qid]["job_ids"]
                ]
                pools[qid]["facets"] = balanced_facet_order(c["candidates"], values)
            else:
                for kind, jid in mapping[qid].items():
                    pools[qid][kind] = rank_by_scores(
                        c["candidates"], {s["chunk_id"]: s["score"] for s in scores[jid]["pairs"]}
                    )
            for candidates in pools[qid].values():
                assert {r["chunk_id"] for r in candidates} == {
                    r["chunk_id"] for r in c["candidates"]
                }
        dump(path / "pools.json", pools)
        evaluate(
            cases,
            hs,
            pools,
            path / "evaluation",
            baseline_arm="R1",
            metadata={
                "stage": args.stage,
                "scoring_sha256": sha(path / "inference/scores.jsonl"),
                "combined_with_depth": False,
            },
        )


if __name__ == "__main__":
    main()
