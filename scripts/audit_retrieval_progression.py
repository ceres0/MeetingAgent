"""Independent standard-library interval audit of every ordered-study case-arm."""

import json
import os
from pathlib import Path


def full(gold, spans):
    mask = 0
    start, end = gold["char_start"], gold["char_end"]
    for s in spans:
        a, b = max(start, s["char_start"]), min(end, s["char_end"])
        if a < b:
            mask |= ((1 << (b - a)) - 1) << (a - start)
    return mask == (1 << (end - start)) - 1


def main():
    root = Path(os.environ.get("MEETING_RETRIEVAL_STUDY_DIR", "reports/retrieval-progression-v1"))
    cases = {
        c["question_id"]: c
        for c in map(
            json.loads,
            Path("reports/dependency-repair-v1/b0-replay/cases.jsonl").read_text().splitlines(),
        )
    }
    count = 0
    witnesses = 0
    for stage in ("01-depth", "02-facets", "03-inputs", "04-diversity"):
        totals = {}
        for row in map(
            json.loads, (root / stage / "evaluation/per_question.jsonl").read_text().splitlines()
        ):
            case = cases[row["question_id"]]
            for name, arm in row["arms"].items():
                final = arm["final"]
                spans = final["source_spans"]
                ordered = sorted(spans, key=lambda s: s["char_start"])
                assert (
                    len(spans) <= 6
                    and sum(s["char_end"] - s["char_start"] for s in spans)
                    == final["chars"]
                    <= 6000
                )
                assert all(
                    a["char_end"] <= b["char_start"]
                    for a, b in zip(ordered, ordered[1:], strict=False)
                )
                flags = [full(g, spans) for g in case["gold_spans"]]
                assert flags == [g["complete"] for g in final["spans"]]
                assert final["complete"] == (all(flags) if flags else None)
                assert final["span_recall"] == (sum(flags) / len(flags) if flags else None)
                ids = [c["chunk_id"] for c in arm["candidate_ranks"]]
                assert len(ids) == len(set(ids))
                if stage != "01-depth":
                    assert set(ids) == {c["chunk_id"] for c in case["candidates"]}
                if name == "B0":
                    assert final == case["B0"]
                if arm["O3"]["status"] == "feasible":
                    o = arm["O3"]
                    assert len(o["source_spans"]) <= 6
                    assert (
                        sum(s["char_end"] - s["char_start"] for s in o["source_spans"])
                        == o["rendered_source_chars"]
                        <= 6000
                    )
                    assert all(full(g, o["source_spans"]) for g in case["gold_spans"])
                    witnesses += 1
                if flags:
                    totals.setdefault((row["group"], name), []).append(
                        (all(flags), sum(flags) / len(flags))
                    )
                count += 1
        summary = json.loads((root / stage / "evaluation/summary.json").read_text())["groups"]
        for (group, name), values in totals.items():
            assert sum(a for a, b in values) == summary[group][name]["complete"]
            assert (
                abs(
                    sum(b for a, b in values) / len(values)
                    - summary[group][name]["macro_span_recall"]
                )
                < 1e-12
            )
    result = {
        "status": "passed",
        "case_arm_results": count,
        "oracle_witnesses": witnesses,
        "method": "independent bitset coverage, source overlap and exact cost checks; not human semantic judging",
    }
    with (root / "independent-audit.json").open("x") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(result)


if __name__ == "__main__":
    main()
