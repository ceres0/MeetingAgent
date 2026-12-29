"""Masked rating provenance and optional control diagnostics. No ML runtime needed."""

from collections import Counter

from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_anchors import CALIBRATION
from scripts.public_eval.exchange_packet import stats
from scripts.public_eval.exchange_wire import (
    ARMS,
    HOME,
    PUBLIC,
    canonical,
    load,
    panel,
    save,
    sha,
)
from scripts.public_eval.semantic_report import agreement

DEVELOPMENT = PUBLIC / "exchange-development.json"
SECOND = PUBLIC / "exchange-secondary.json"
FROZEN = "d5f63bc8931bf46a1978aaa7b77193fa1cbda6b622819558c1e649c2689c7122"


def category(tag):
    return "R" if tag in set("TSCO") else tag


def secondary(stage):
    info = load(HOME / f"{stage}-review/result.json")
    chosen = load(CALIBRATION)["q35"]["zero"]
    require(chosen["correct"] >= 64 and min(chosen["by_kind"].values()) >= 12, "not qualified")
    signs = {k: (a, b) for k, a, b in info["rows"]}
    labels = []
    used = set()

    def vote(s):
        return "A" if s > 0 else "R" if s < 0 else "U"

    for row, items in panel(stage)[1]:
        for _, _, state, refs, t in items:
            if state != "ok":
                labels.append("XXXX")
                continue
            key = sha(canonical([row[0], sorted(refs), t]))
            used.add(key)
            a, b = signs[key]
            score = (a + b) / 2
            labels.append(vote(score) + ("A" if score >= 1.25 else "R") + vote(a) + vote(b))
    require(
        len(used) == len(info["rows"]) and len(used) * 2 == info["calls"],
        "unexpected reading coverage",
    )
    return {"codes": labels, "cost": {k: v for k, v in info.items() if k != "rows"}}


def agreement_table(labels, code):
    left = [category(v) for v in labels if v != "X"]
    comparisons = {}
    paired = [v for v in code if v != "XXXX"]
    for i, mode in enumerate(("raw", "calibrated", "first_order", "second_order")):
        right = [v[i] for v in paired]
        rows = [{"label": a, "other": b} for a, b in zip(left, right, strict=True)]
        comparisons[mode] = agreement(rows) | {
            "matrix": dict(Counter(x["label"] + x["other"] for x in rows))
        }
        for title, tag in [("shared_A", "A"), ("shared_R", "R")]:
            comparisons[mode][title] = sum(x["label"] == x["other"] == tag for x in rows)
        comparisons[mode]["identified"] = agreement(
            [x for x in rows if "U" not in (x["label"], x["other"])]
        )
    comparisons["position_agreement"] = sum(t[2] == t[3] for t in paired)
    return comparisons


def calibration():
    data = secondary("dev")
    tags = load(HOME / "dev-readings.json")
    labels = "".join(tags["labels"])
    totals = {}
    for model in ["base", "initial", "proposal"]:
        rows = load(HOME / f"dev-{model}-wire.json")["rows"]
        arms = {}
        for a in ARMS:
            counts = Counter()
            for t, r in zip(labels, rows, strict=True):
                if r["id"].endswith(a):
                    counts[category(t)] += 1
                    if t == "X":
                        continue
                    ok = r["daily"]["decision"] in ("pass", "warn")
                    if ok and category(t) == "R":
                        counts["miss"] += 1
                        counts["miss_" + t] += 1
                    if not ok and t == "A":
                        counts["false"] += 1
            arms[a] = dict(counts)
        totals[model] = arms
    audit = load(HOME / "audit-review/result.json")
    full = load(HOME / "known-reader-q35/result.json")
    require(audit["input"] == full["input"], "compared different control prompts")
    same = sum(
        (a + b > 0) == (c + d > 0)
        for (_, a, b), (_, c, d) in zip(audit["rows"], full["rows"], strict=True)
    )
    summary = {
        "controls": {
            "direct_ms": full["ms"],
            "cached_ms": audit["ms"],
            "hits": same,
            "n": len(full["rows"]),
        },
        "development": {
            "readers": agreement_table(labels, data["codes"]),
            "cost": data["cost"],
            "actions": totals,
        },
        "input": tags["input"],
        "labels": sha(canonical(tags)),
        "generations": stats("dev"),
    }
    save(DEVELOPMENT, summary)
    print(totals)


if __name__ == "__main__":
    calibration()
