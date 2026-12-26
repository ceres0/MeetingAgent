"""Same-policy own-parent versus cross-inferred-parent reranker-input study.

All three existing datasets are used regression data. Retrieval pools, budgets,
source geometry, metadata and gold stay frozen; only model input can differ.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from trace_dependency_experiment import dump, score, sha

from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.local_reranker import digest, rank_by_scores
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig
from meeting_agent.retrieval_metrics import ranked_metrics
from meeting_agent.schemas import Chunk

ROOT = Path("reports/cross-parent-context-v1")
BASE = Path("reports/dependency-repair-v1/b0-replay")
V3 = Path("reports/aspect-recall-v1/new-source")


def load_inputs():
    cases = list(map(json.loads, (BASE / "cases.jsonl").read_text().splitlines()))
    old = {
        r["question_id"]: r
        for r in map(
            json.loads,
            Path("reports/reranker-v1/evaluation/per_question.jsonl").read_text().splitlines(),
        )
    }
    for c in cases:
        c["R1"] = old[c["question_id"]]["arms"]["R1_fused20"]
        c["hierarchy_file"] = str(BASE / "hierarchies" / f"{c['meeting_id']}.json")
    data = json.loads(
        Path("data/local/meeting-corpus/evaluation/retrieval-next-holdout-v3.json").read_text()
    )
    candidates = {r["question_id"]: r for r in json.loads((V3 / "candidates.json").read_text())}
    reference = {
        r["question_id"]: r
        for r in map(json.loads, (V3 / "evaluation/per_question.jsonl").read_text().splitlines())
    }
    for c in data["cases"]:
        qid = c["case_id"]
        r = reference[qid]["arms"]["R1"]
        cases.append(
            {
                "question_id": qid,
                "meeting_id": c["meeting_id"],
                "question": c["question"],
                "group": "used_validation_v3",
                "gold_spans": c["expected"]["gold_spans"],
                "required_facts": c["expected"]["required_facts"],
                "candidates": candidates[qid]["candidates"],
                "R1": r,
                "hierarchy_file": str(V3 / "hierarchies" / f"{c['meeting_id']}.json"),
            }
        )
    hs = {}
    for c in cases:
        if c["meeting_id"] in hs:
            continue
        h = json.loads(Path(c["hierarchy_file"]).read_text())
        hs[c["meeting_id"]] = ChunkHierarchy(
            children=[Chunk.model_validate(x) for x in h["children"]],
            parents=[Chunk.model_validate(x) for x in h["parents"]],
            transcript=h["transcript"],
            config=RefinedSemanticChunkingConfig(**h["config"]),
            diagnostics=h["diagnostics"],
        )
    return cases, hs


def prepare():
    from meeting_agent.cross_parent_context import build_model_contexts

    output = ROOT / "experiment"
    output.mkdir(parents=True, exist_ok=False)
    cases, hs = load_inputs()
    views = {}
    diags = []
    for mid, h in hs.items():
        source_hash = hashlib.sha256(h.transcript.encode()).hexdigest()
        for arm, cross in [("within", False), ("cross", True)]:
            before = [c.model_dump(mode="json") for c in h.children]
            result, diagnostics = build_model_contexts(
                h, allow_cross_parent=cross, max_context_chars=400
            )
            assert before == [c.model_dump(mode="json") for c in h.children]
            views[mid, arm] = result
            diags.append(
                {
                    "meeting_id": mid,
                    "arm": arm,
                    "source_sha256": source_hash,
                    "diagnostics": diagnostics,
                    "changed_children": [
                        {"chunk_id": key, **value}
                        for key, value in result.items()
                        if value["text"] != next(c.text for c in h.children if c.chunk_id == key)
                    ],
                }
            )
    dump(output / "source-diagnostics.json", diags)
    jobs = []
    mapping = {}
    for c in cases:
        mid, qid = c["meeting_id"], c["question_id"]
        mapping[qid] = {}
        for arm in ("within", "cross"):
            jid = qid + ":" + arm
            mapping[qid][arm] = jid
            jobs.append(
                {
                    "question_id": jid,
                    "query": c["question"],
                    "documents": [
                        {"chunk_id": r["chunk_id"], "text": views[mid, arm][r["chunk_id"]]["text"]}
                        for r in c["candidates"]
                    ],
                }
            )
    dump(output / "jobs.json", {"scope": "source-only, no gold/facts to model", "jobs": jobs})
    dump(output / "mapping.json", mapping)
    paths = [
        Path("src/meeting_agent") / n
        for n in (
            "cross_parent_context.py",
            "chunk_context.py",
            "chunking.py",
            "schemas.py",
            "parent_context.py",
            "local_reranker.py",
            "retrieval_metrics.py",
        )
    ] + [Path(__file__), Path("scripts/trace_dependency_experiment.py")]
    inputs = sorted({Path(c["hierarchy_file"]) for c in cases} | {
        BASE / "cases.jsonl",
        Path("reports/reranker-v1/evaluation/per_question.jsonl"),
        V3 / "evaluation/per_question.jsonl", V3 / "candidates.json",
        Path("data/local/meeting-corpus/evaluation/hybrid-qa-v1.json"),
        Path("data/local/meeting-corpus/evaluation/chunking-core-holdout-v2.json"),
        Path("data/local/meeting-corpus/evaluation/retrieval-next-holdout-v3.json"),
    })
    dump(
        output / "preregistration.json",
        {
            "frozen_at": datetime.now(UTC).isoformat(),
            "jobs_sha256": sha(output / "jobs.json"),
            "model_manifest_sha256": sha(Path("reports/reranker-v1/model-manifest.json")),
            "arms": {
                "R1": "raw original child text",
                "within": "same new rule, constrained to own parent",
                "cross": "same new rule, crossing only inferred boundaries",
            },
            "fixed": "original frozen fused20 pools; original child/parent geometry, source metadata,6000chars,6units, reranker model/precision",
            "all_data_used": True,
            "no_new_holdout_claim": True,
            "no_tuning_after_outcomes": True,
            "code_sha256": {str(p): sha(p) for p in paths},
            "input_sha256": {str(p): sha(p) for p in inputs},
        },
    )
    (output / "source").mkdir()
    for p in paths:
        (output / "source" / p.name).write_bytes(p.read_bytes())
    target = Path("runtime/cross-parent-context-v1/scores.sqlite")
    target.parent.mkdir(parents=True, exist_ok=True)
    assert not target.exists()
    out = sqlite3.connect(target)
    original = sqlite3.connect(
        Path("runtime/reranker-scores.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    )
    original.backup(out)
    original.close()
    for cache in (
        "runtime/progression-reranker-scores.sqlite",
        "runtime/aspect-recall-v1/reranker-scores.sqlite",
        "runtime/aspect-holdout-v3/reranker-scores.sqlite",
    ):
        latest = sqlite3.connect(Path(cache).resolve().as_uri() + "?mode=ro", uri=True)
        for row in latest.execute("SELECT fingerprint,query_hash,text_hash,score,tokens FROM scores"):
            current = out.execute(
                "SELECT score,tokens FROM scores WHERE fingerprint=? AND query_hash=? AND text_hash=?",
                row[:3],
            ).fetchone()
            assert current is None or current == row[3:]
            out.execute("INSERT OR IGNORE INTO scores VALUES(?,?,?,?,?)", row)
        latest.close()
    out.commit()
    out.close()
    print(
        {
            "cases": len(cases),
            "meetings": len(hs),
            "jobs": len(jobs),
            "pairs": sum(len(j["documents"]) for j in jobs),
        }
    )


def evaluate():
    path = ROOT / "experiment"
    assert json.loads((path / "inference/summary.json").read_text())["status"] == "completed"
    pre = json.loads((path / "preregistration.json").read_text())
    identity = json.loads((path / "inference/identity.json").read_text())
    assert pre["jobs_sha256"] == identity["jobs_sha256"] == sha(path / "jobs.json")
    for p, expected in (pre["code_sha256"] | pre["input_sha256"]).items():
        assert sha(Path(p)) == expected, p
    jobs = {j["question_id"]: j for j in json.loads((path / "jobs.json").read_text())["jobs"]}
    raw = {
        r["question_id"]: r
        for r in map(json.loads, (path / "inference/scores.jsonl").read_text().splitlines())
    }
    assert set(jobs) == set(raw)
    for jid, r in raw.items():
        job = jobs[jid]
        docs = {d["chunk_id"]: d["text"] for d in job["documents"]}
        assert r["query_sha256"] == digest(job["query"])
        assert {s["chunk_id"] for s in r["pairs"]} == set(docs)
        for s in r["pairs"]:
            assert s["text_sha256"] == digest(docs[s["chunk_id"]])
    mapping = json.loads((path / "mapping.json").read_text())
    cases, hs = load_inputs()
    out = path / "evaluation"
    out.mkdir(exist_ok=False)
    records = []
    with (out / "per_question.jsonl").open("x") as f:
        for c in cases:
            h = hs[c["meeting_id"]]
            by = {x.chunk_id: x for x in h.children}
            qid = c["question_id"]
            pools = {"R1": c["R1"]["candidate_ranks"]}
            for arm, jid in mapping[qid].items():
                pools[arm] = rank_by_scores(
                    c["candidates"], {r["chunk_id"]: r["score"] for r in raw[jid]["pairs"]}
                )
            arms = {}
            for arm, pool in pools.items():
                assert {r["chunk_id"] for r in pool} == {r["chunk_id"] for r in c["candidates"]}
                context, trace = pack_parent_context(h, pool, c["question"])
                metrics = score(c["gold_spans"], context)
                if arm == "R1":
                    assert metrics == c["R1"]["metrics"]
                gold = [(g["char_start"], g["char_end"]) for g in c["gold_spans"]]
                items = [
                    [
                        (p.char_start, p.char_end)
                        for p in h.parents
                        if p.char_start < by[r["chunk_id"]].char_end
                        and by[r["chunk_id"]].char_start < p.char_end
                    ]
                    for r in pool
                ]
                arms[arm] = {
                    "metrics": metrics,
                    "candidate_ranks": pool,
                    "packing": trace,
                    "parent_metrics": ranked_metrics(gold, items),
                }
            row = {
                "question_id": qid,
                "meeting_id": c["meeting_id"],
                "group": c["group"],
                "answerable": bool(c["gold_spans"]),
                "arms": arms,
            }
            records.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    groups = {}
    for group in ("regression", "used_validation", "used_validation_v3"):
        rows = [r for r in records if r["group"] == group and r["answerable"]]
        groups[group] = {}
        for arm in ("R1", "within", "cross"):
            groups[group][arm] = {
                "complete": sum(r["arms"][arm]["metrics"]["complete"] for r in rows),
                "answerable": len(rows),
                "macro_span_recall": mean(r["arms"][arm]["metrics"]["span_recall"] for r in rows),
                "parent_recall_at5": mean(
                    r["arms"][arm]["parent_metrics"]["at_k"]["5"]["recall"] for r in rows
                ),
                "parent_mrr_at20": mean(
                    r["arms"][arm]["parent_metrics"]["rr_full_item_at_20"] for r in rows
                ),
                "mean_chars": mean(r["arms"][arm]["metrics"]["chars"] for r in rows),
                "comparisons": {
                    baseline: {
                        "wins": [
                            r["question_id"]
                            for r in rows
                            if r["arms"][arm]["metrics"]["complete"]
                            and not r["arms"][baseline]["metrics"]["complete"]
                        ],
                        "losses": [
                            r["question_id"]
                            for r in rows
                            if not r["arms"][arm]["metrics"]["complete"]
                            and r["arms"][baseline]["metrics"]["complete"]
                        ],
                    }
                    for baseline in ("R1", "within")
                },
            }
    dump(
        out / "summary.json",
        {"status": "completed", "groups": groups, "model_identity": identity, "new_holdout": False},
    )
    with (out / "per_question_comparison.csv").open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["question_id", "group", "answerable"]
            + [
                f"{a}_{m}"
                for m in ("complete", "span_recall", "chars")
                for a in ("R1", "within", "cross")
            ]
        )
        for r in records:
            w.writerow(
                [r["question_id"], r["group"], r["answerable"]]
                + [
                    r["arms"][a]["metrics"][m]
                    for m in ("complete", "span_recall", "chars")
                    for a in ("R1", "within", "cross")
                ]
            )
    print(json.dumps(groups, ensure_ascii=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["prepare", "evaluate"])
    args = p.parse_args()
    prepare() if args.action == "prepare" else evaluate()
