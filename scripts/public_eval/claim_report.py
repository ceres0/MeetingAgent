"""Compare the legacy lexical guard to the release and an independent CPU reader.

Without --write this reads only anonymized aggregates. With --write the frozen
data and score files must have been built first. No model or network required.
"""

import argparse
import json
import math
import statistics
from collections import Counter, defaultdict

from meeting_agent.studio.claim_guard import ClaimGuard, signal
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from scripts.public_eval.claim_scores import PUBLIC, WORK, data, read

FIRST = PUBLIC / "claim-study.json"
PRIOR = PUBLIC / "claim-final.json"
REPORT = PUBLIC / "claim-release.json"
REVIEW = PUBLIC / "claim-review.json"


def bucket(label, index):
    if label != "paraphrases":
        return label
    groups = json.loads(REVIEW.read_text())
    return next(
        k
        for k in ("risk", "abstained", "mixed_abstention", "unclear", "supported")
        if index in [int(v) for v in groups[k]]
    )


def row_flags(quote, claim, output):
    pool = {f"t{i + 1}": {"text": v} for i, v in enumerate(quote)}
    before = False
    try:
        check_values([{"text": claim, "refs": list(pool)}], pool)
    except AgentError:
        before = True

    class Replay:
        def score(self, sources, candidate):
            if (sources, candidate) != (quote, claim):
                raise ValueError("different pair")
            return output

    rule = ClaimGuard().review(claim, quote)
    joint = ClaimGuard(Replay()).review(claim, quote)
    return {
        "total": 1,
        "legacy": int(before),
        "rules": int(bool(rule)),
        "contradiction": int(output is not None and output[2] >= 0.5),
        "nli": int(output is not None and bool(signal(output))),
        "unscored": int(output is None),
        "default": int(before or bool(rule)),
        "enhanced": int(before or bool(joint)),
    }


def compare(source, split):
    scores = json.loads((WORK / f"nli-{source}-{split}.json").read_text())
    classes = {row[2]: row[1] for row in read(source)} if source != "paraphrases" else {}
    grouped = defaultdict(Counter)
    total = Counter()
    elapsed = []
    for i, (key, quotes, claim) in enumerate(data(source, split), 1):
        vector, duration = scores.pop(key)
        if vector is not None:
            if (
                len(vector) != 3
                or not all(math.isfinite(v) and 0 <= v <= 1 for v in vector)
                or abs(sum(vector) - 1) > 1e-5
            ):
                raise ValueError("model output")
            elapsed.append(duration)
        group = bucket(source, i)
        if source == "pairs":
            group = "original" if key.endswith("+") else classes[key]
        counts = row_flags(quotes, claim, vector)
        grouped[group].update(counts)
        if group != "original":
            total.update(counts)
    if scores:
        raise ValueError("unexpected model rows")
    return {
        "summary": total,
        "groups": dict(grouped),
        "cpu_ms": {
            "scored": len(elapsed),
            "p50": round(statistics.median(elapsed), 2) if elapsed else None,
            "p95": sorted(elapsed)[math.ceil(0.95 * len(elapsed)) - 1] if elapsed else None,
        },
    }


def build():
    result = {
        f"{source}_{split}": compare(source, split)
        for source, splits in {
            "pairs": ["dev", "extra"],
            "natural": ["dev", "test"],
            "selected": ["dev", "test"],
            "paraphrases": ["dev"],
        }.items()
        for split in splits
    }
    return {
        "pairs": json.loads((WORK / "pairs-meta.json").read_text()),
        "direct": json.loads((WORK / "natural-meta.json").read_text()),
        "projection": {"short": 7, "empty_or_over_800": 5, "no_overlap": 1, "selected": 485},
        "groups": result,
    }


def verify(result):
    review = json.loads(REVIEW.read_text())
    groups = result["groups"]
    for key in ["pairs", "direct"]:
        assert result[key]["fingerprint"] == review[key]
    assert (
        sum(x["total"] for x in result["direct"]["counts"].values())
        == sum(result["projection"].values())
        == 498
    )
    keys = {"legacy", "rules", "contradiction", "unscored", "nli", "default", "enhanced", "total"}
    for label, info in groups.items():
        total = Counter()
        for kind, counts in info["groups"].items():
            n = counts["total"]
            assert set(counts) == keys and all(
                type(v) is int and 0 <= v <= n for v in counts.values()
            )
            assert max(counts["rules"], counts["legacy"]) <= counts["default"] <= counts["enhanced"]
            assert counts["contradiction"] <= counts["nli"] <= n - counts["unscored"]
            if kind != "original":
                total.update(counts)
            if label.startswith("paraphrases"):
                assert n == len(review[kind])
        assert dict(total) == info["summary"]
        assert (
            sum(c["total"] - c["unscored"] for c in info["groups"].values())
            == info["cpu_ms"]["scored"]
        )
    for split, n in (("dev", 572), ("extra", 324)):
        pair = groups["pairs_" + split]
        assert pair["summary"]["total"] == pair["groups"]["original"]["total"] == n
        for kind, count in pair["groups"].items():
            if kind != "original":
                assert result["pairs"]["counts"][split][kind] == count["total"]
        assert pair["groups"]["original"]["default"] == 0
    for name, n in (("natural", 7), ("selected", 485)):
        assert sum(groups[f"{name}_{k}"]["summary"]["total"] for k in ["dev", "test"]) == n
    labels = [
        int(t)
        for k in ("risk", "abstained", "mixed_abstention", "unclear", "supported")
        for t in review[k]
    ]
    assert (
        sorted(labels) == list(range(1, 49)) and groups["paraphrases_dev"]["summary"]["total"] == 48
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = build() if args.write else json.loads(REPORT.read_text())
    verify(result)
    verify(json.loads(FIRST.read_text()))
    verify(json.loads(PRIOR.read_text()))
    if args.write:
        REPORT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    for name, item in result["groups"].items():
        print(name, dict(item["summary"]))
