"""Standard-library audit of frozen model ordering and original-span coverage."""

import argparse
import hashlib
import json
import math
from pathlib import Path


def covered(gold, spans):
    cursor = gold["char_start"]
    for span in sorted(spans, key=lambda x: x["char_start"]):
        if span["char_end"] <= cursor:
            continue
        if span["char_start"] > cursor:
            break
        cursor = max(cursor, span["char_end"])
    return cursor >= gold["char_end"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, default=Path("reports/reranker-v1"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    p = args.experiment

    def sha(f):
        return hashlib.sha256(f.read_bytes()).hexdigest()

    pre = json.loads((p / "preregistration.json").read_text())
    identity = json.loads((p / "inference/identity.json").read_text())
    assert sha(p / "jobs.json") == pre["jobs_sha256"] == identity["jobs_sha256"]
    jobs = {j["question_id"]: j for j in json.loads((p / "jobs.json").read_text())["jobs"]}
    scored = {
        s["question_id"]: s
        for s in map(json.loads, (p / "inference/scores.jsonl").read_text().splitlines())
    }
    cases = {
        c["question_id"]: c
        for c in map(
            json.loads,
            Path("reports/dependency-repair-v1/b0-replay/cases.jsonl").read_text().splitlines(),
        )
    }
    groups = {}
    checks = 0
    pairs = 0
    for row in map(json.loads, (p / "evaluation/per_question.jsonl").read_text().splitlines()):
        q = row["question_id"]
        job = jobs[q]
        raw = scored[q]
        case = cases[q]
        assert hashlib.sha256(job["query"].encode()).hexdigest() == raw["query_sha256"]
        docs = {d["chunk_id"]: d["text"] for d in job["documents"]}
        values = {}
        for pair in raw["pairs"]:
            assert (
                hashlib.sha256(docs[pair["chunk_id"]].encode()).hexdigest() == pair["text_sha256"]
            )
            assert (
                math.isfinite(pair["score"])
                and 0 < pair["pair_tokens"] <= identity["identity"]["max_pair_tokens"]
            )
            values[pair["chunk_id"]] = pair["score"]
            pairs += 1
        for arm, initial in [
            ("B0", case["candidates"]),
            ("R1_fused20", job["fused20"]),
            ("R2_route_union", job["route_union"]),
        ]:
            actual = row["arms"][arm]
            order = (
                initial
                if arm == "B0"
                else [
                    initial[i]
                    for i in sorted(
                        range(len(initial)), key=lambda i: (-values[initial[i]["chunk_id"]], i)
                    )[:20]
                ]
            )
            assert [r["chunk_id"] for r in actual["candidate_ranks"]] == [
                r["chunk_id"] for r in order
            ]
            spans = actual["metrics"]["source_spans"]
            ordered = sorted(spans, key=lambda s: s["char_start"])
            assert len(spans) <= 6 and all(
                a["char_end"] <= b["char_start"] for a, b in zip(ordered, ordered[1:], strict=False)
            )
            assert (
                sum(s["char_end"] - s["char_start"] for s in spans)
                == actual["metrics"]["chars"]
                <= 6000
            )
            flags = [covered(g, spans) for g in case["gold_spans"]]
            assert flags == [s["complete"] for s in actual["metrics"]["spans"]]
            assert actual["metrics"]["complete"] == (all(flags) if flags else None)
            if flags:
                groups.setdefault((case["group"], arm), []).append(
                    (all(flags), sum(flags) / len(flags))
                )
            checks += 1
    summary = json.loads((p / "evaluation/summary.json").read_text())
    for (group, arm), rows in groups.items():
        assert summary["groups"][group][arm]["complete"] == sum(c for c, _ in rows)
        assert math.isclose(
            summary["groups"][group][arm]["macro_span_recall"],
            sum(s for _, s in rows) / len(rows),
            abs_tol=1e-12,
        )
    result = {
        "status": "passed",
        "case_arm_checks": checks,
        "real_scored_pairs": pairs,
        "new_model_calls": 0,
        "scope": "independent ordering, input provenance, original-span scores, budgets, no-overlap and summary audit; not human semantic review",
        "evaluation_sha256": sha(p / "evaluation/per_question.jsonl"),
    }
    with args.output.open("x") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
