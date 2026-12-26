"""Trace each required source span across the frozen three-arm experiment."""

import json

from evaluate_cross_parent_context import ROOT, load_inputs

from meeting_agent.retrieval_metrics import complete, merge_spans


def missing(span, returned):
    low, high = span
    result = []
    for left, right in merge_spans(returned):
        if right <= low or left >= high:
            continue
        if left > low:
            result.append((low, left))
        low = max(low, right)
    if low < high:
        result.append((low, high))
    return result


def main():
    cases, hs = load_inputs()
    results = {
        r["question_id"]: r
        for r in map(json.loads, (ROOT / "experiment/evaluation/per_question.jsonl").read_text().splitlines())
    }
    with (ROOT / "evidence-trace.jsonl").open("x") as out:
        for case in cases:
            h = hs[case["meeting_id"]]
            children = {c.chunk_id: c for c in h.children}
            parents = {p.chunk_id: p for p in h.parents}
            for arm, result in results[case["question_id"]]["arms"].items():
                returned = [(s["char_start"], s["char_end"]) for s in result["metrics"]["source_spans"]]
                pool = [children[r["chunk_id"]] for r in result["candidate_ranks"]]
                reachable = [(parents[c.parent_id].char_start, parents[c.parent_id].char_end) for c in pool]
                rows = []
                for i, gold in enumerate(case["gold_spans"]):
                    span = (gold["char_start"], gold["char_end"])
                    done, candidate = complete(span, returned), complete(span, reachable)
                    overlaps = [
                        {"child_id": c.chunk_id, "child_span": [c.char_start, c.char_end], "parent_id": c.parent_id, "parent_span": [parents[c.parent_id].char_start, parents[c.parent_id].char_end], "rank": rank}
                        for rank, c in enumerate(pool, 1)
                        if parents[c.parent_id].char_start < span[1] and span[0] < parents[c.parent_id].char_end
                    ]
                    rows.append({
                        "evidence_index": i, "gold": gold,
                        "parent_pool_complete": candidate, "final_complete": done,
                        "parent_evidence_completion_rank": result["parent_metrics"]["evidence_completion_ranks"][i],
                        "parent_candidates": overlaps,
                        "missing": [{"char_start": a, "char_end": b, "text": h.transcript[a:b]} for a, b in missing(span, returned)],
                        "observed_stage": "returned" if done else "candidate_pool_source_gap" if not candidate else "return_selection_or_budget_crop",
                        "causal_scope": "source-coordinate observation; does not prove semantic sufficiency or budget feasibility",
                    })
                out.write(json.dumps({
                    "question_id": case["question_id"], "group": case["group"], "meeting_id": case["meeting_id"], "arm": arm,
                    "question": case["question"], "evidence": rows, "returned_source_spans": result["metrics"]["source_spans"],
                    "reranker_context_not_counted_as_returned_evidence": True,
                }, ensure_ascii=False) + "\n")
    print({"cases": len(cases), "arms": 3, "records": len(cases) * 3})


if __name__ == "__main__":
    main()
