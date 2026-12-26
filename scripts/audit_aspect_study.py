"""Independent interval audit of old and newly reserved source comparisons."""

import json
from pathlib import Path


def full(gold, spans):
    a, b = gold["char_start"], gold["char_end"]
    mask = 0
    for s in spans:
        low, high = max(a, s["char_start"]), min(b, s["char_end"])
        if low < high:
            mask |= ((1 << (high - low)) - 1) << (low - a)
    return mask == (1 << (b - a)) - 1


def main():
    root = Path("reports/aspect-recall-v1")
    old = {
        c["question_id"]: c["gold_spans"]
        for c in map(
            json.loads,
            Path("reports/dependency-repair-v1/b0-replay/cases.jsonl").read_text().splitlines(),
        )
    }
    new = {
        c["case_id"]: c["expected"]["gold_spans"]
        for c in json.loads(
            Path("data/local/meeting-corpus/evaluation/retrieval-next-holdout-v3.json").read_text()
        )["cases"]
    }
    count = 0
    positive = 0
    for path, golds, key in [
        (root / "evaluation/per_question.jsonl", old, "final"),
        (root / "new-source/evaluation/per_question.jsonl", new, "metrics"),
    ]:
        for row in map(json.loads, path.read_text().splitlines()):
            for arm in row["arms"].values():
                metrics = arm[key]
                spans = metrics["source_spans"]
                ordered = sorted(spans, key=lambda s: s["char_start"])
                assert len(spans) <= 6 and all(
                    a["char_end"] <= b["char_start"]
                    for a, b in zip(ordered, ordered[1:], strict=False)
                )
                assert (
                    sum(s["char_end"] - s["char_start"] for s in spans) == metrics["chars"] <= 6000
                )
                flags = [full(g, spans) for g in golds[row["question_id"]]]
                assert flags == [s["complete"] for s in metrics["spans"]]
                assert metrics["complete"] == (all(flags) if flags else None)
                assert metrics["span_recall"] == (sum(flags) / len(flags) if flags else None)
                count += 1
                positive += bool(flags)
    result = {
        "status": "passed",
        "case_arm_results": count,
        "answerable_case_arms": positive,
        "scope": "independent source-interval coverage and deduplicated character budgets; not human semantic review",
    }
    with (root / "independent-audit.json").open("x") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(result)


if __name__ == "__main__":
    main()
