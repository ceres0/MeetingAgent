"""Independent query-recall and return-selection experiments, using real local scores."""

import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from retrieval_progression_common import load_sources
from trace_dependency_experiment import dump, oracle, reachable, score, sha

from meeting_agent.aspect_recall import coverage_select
from meeting_agent.local_reranker import digest, rank_by_scores
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.retrieval_metrics import ranked_metrics

ROOT = Path("reports/aspect-recall-v1")


def main():
    assert json.loads((ROOT / "inference/summary.json").read_text())["status"] == "completed"
    cases, hs = load_sources()
    pools = json.loads((ROOT / "recall/pools.json").read_text())
    mapping = json.loads((ROOT / "recall/mapping.json").read_text())
    jobs = {
        j["question_id"]: j for j in json.loads((ROOT / "recall/jobs.json").read_text())["jobs"]
    }
    raw = {
        r["question_id"]: r
        for r in map(json.loads, (ROOT / "inference/scores.jsonl").read_text().splitlines())
    }
    assert json.loads((ROOT / "inference/identity.json").read_text())["jobs_sha256"] == sha(
        ROOT / "recall/jobs.json"
    )
    for jid, r in raw.items():
        j = jobs[jid]
        docs = {d["chunk_id"]: d["text"] for d in j["documents"]}
        assert r["query_sha256"] == digest(j["query"])
        assert len(r["pairs"]) == len(docs)
        for v in r["pairs"]:
            assert v["text_sha256"] == digest(docs[v["chunk_id"]])
    old = {
        r["question_id"]: r
        for r in map(
            json.loads,
            Path("reports/reranker-v1/evaluation/per_question.jsonl").read_text().splitlines(),
        )
    }
    out = ROOT / "evaluation"
    out.mkdir(exist_ok=False)
    dump(
        out / "manifest.json",
        {
            "at": datetime.now(UTC).isoformat(),
            "input_scores_sha256": sha(ROOT / "inference/scores.jsonl"),
            "source_sha256": sha(Path("src/meeting_agent/aspect_recall.py")),
            "formal_gold_changed": False,
            "independent_arms": True,
        },
    )
    records = []
    with (out / "per_question.jsonl").open("x") as f:
        for c in cases:
            qid = c["question_id"]
            h = hs[c["meeting_id"]]
            r1 = old[qid]["arms"]["R1_fused20"]["candidate_ranks"]
            new = rank_by_scores(
                pools[qid],
                {p["chunk_id"]: p["score"] for p in raw[mapping[qid]["recall_job"]]["pairs"]},
            )
            aspects = [
                {p["chunk_id"]: p["score"] for p in raw[j]["pairs"]}
                for j in mapping[qid]["selection_jobs"]
            ]
            variants = {
                "B0": c["candidates"],
                "R1": r1,
                "aspect_recall": new,
                "aspect_selection": r1,
            }
            arms = {}
            for name, ranked in variants.items():
                evidence, trace = (
                    coverage_select(h, ranked, c["question"], aspects)
                    if name == "aspect_selection"
                    else pack_parent_context(h, ranked, c["question"])
                )
                final = score(c["gold_spans"], evidence)
                if name == "B0":
                    assert final == c["B0"]
                if name == "R1":
                    assert final == old[qid]["arms"]["R1_fused20"]["metrics"]
                by = {x.chunk_id: x for x in h.children}
                gold = [(g["char_start"], g["char_end"]) for g in c["gold_spans"]]
                child = [
                    [(by[r["chunk_id"]].char_start, by[r["chunk_id"]].char_end)] for r in ranked
                ]
                parent = [
                    [
                        (p.char_start, p.char_end)
                        for p in h.parents
                        if p.char_start < by[r["chunk_id"]].char_end
                        and by[r["chunk_id"]].char_start < p.char_end
                    ]
                    for r in ranked
                ]
                arms[name] = {
                    "final": final,
                    "candidate_ranks": ranked,
                    "packing": trace,
                    "pool_parent": score(c["gold_spans"], reachable(h, ranked)),
                    "O3": oracle(h, c["gold_spans"], ranked, c["question"]),
                    "child_metrics": ranked_metrics(gold, child),
                    "parent_metrics": ranked_metrics(gold, parent),
                }
            record = {
                "question_id": qid,
                "meeting_id": c["meeting_id"],
                "group": c["group"],
                "answerable": bool(c["gold_spans"]),
                "arms": arms,
            }
            records.append(record)
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    summary = {}
    for group in ("regression", "used_validation"):
        rows = [r for r in records if r["group"] == group and r["answerable"]]
        summary[group] = {}
        for name in records[0]["arms"]:
            a = [r["arms"][name] for r in rows]
            summary[group][name] = {
                "complete": sum(x["final"]["complete"] for x in a),
                "answerable": len(rows),
                "macro_span_recall": mean(x["final"]["span_recall"] for x in a),
                "mean_chars": mean(x["final"]["chars"] for x in a),
                "candidate_parent_complete": sum(x["pool_parent"]["complete"] for x in a),
                "O3_feasible": sum(x["O3"]["status"] == "feasible" for x in a),
                "parent_recall_at5": mean(x["parent_metrics"]["at_k"]["5"]["recall"] for x in a),
                "wins": [
                    r["question_id"]
                    for r in rows
                    if r["arms"][name]["final"]["complete"]
                    and not r["arms"]["R1"]["final"]["complete"]
                ],
                "losses": [
                    r["question_id"]
                    for r in rows
                    if not r["arms"][name]["final"]["complete"]
                    and r["arms"]["R1"]["final"]["complete"]
                ],
            }
    dump(out / "summary.json", {"status": "completed", "groups": summary})
    eligible = [
        name
        for name in ("aspect_recall", "aspect_selection")
        if all(not summary[g][name]["losses"] for g in summary)
        and sum(summary[g][name]["complete"] for g in summary)
        > sum(summary[g]["R1"]["complete"] for g in summary)
    ]
    winner = (
        min(
            eligible,
            key=lambda n: (
                -sum(summary[g][n]["complete"] for g in summary),
                -mean(r["arms"][n]["final"]["span_recall"] for r in records if r["answerable"]),
                mean(r["arms"][n]["final"]["chars"] for r in records if r["answerable"]),
                0 if n == "aspect_recall" else 1,
            ),
        )
        if eligible
        else "R1"
    )
    dump(
        ROOT / "provisional-selection.json",
        {
            "selected": winner,
            "eligible_new_arms": eligible,
            "status": "implementation tests and final profile freeze required before opening new sources",
        },
    )
    print(json.dumps(summary, ensure_ascii=False))
    print("selected", winner)


if __name__ == "__main__":
    main()
