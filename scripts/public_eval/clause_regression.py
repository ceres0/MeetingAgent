"""Whole-answer preflight. Before any unseen reply, replay every historical unit."""

import argparse
from collections import Counter
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import clause_policy
from scripts.public_eval import clause_history as historical
from scripts.public_eval.bullet_service import one
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

VARIANTS = {
    "compat": ("off", False),
    "isolate": ("off", True),
    "evidence": ("direct", True),
    "ranked": ("ranked", True),
    "rank_only": ("ranked", False),
}
OUTPUT = PUBLIC / "clause-history.json"
SUMMARY = PUBLIC / "clause-regression.json"
DELIVERY = PUBLIC / "clause-regression-release.json"


def scope(r):
    if not r.labels and r.panel in historical.PAST[:3]:
        return ["excluded", []]
    return one(r.row, len(r.labels))


def replay(rows, variant):
    gate, keep = VARIANTS[variant]
    with patch.multiple(clause_policy, GUARD=gate, RECOVER=keep):
        result = [scope(r) for r in rows]
    print(variant, len(rows), Counter(status for status, q in result), flush=True)
    return result


def original():
    return {k: historical.legacy(k) for k in ("base", "release")}


def collect():
    require(__version__ == "1.67.0", "use frozen candidate")
    requests = list(historical.study())
    check = sha(canonical([r.description() for r in requests]))
    require(
        check == "8dbbf909525a0458c57f9dacc2a60497987fd34fdfd771618fdc7442062c8952",
        "changed population",
    )
    versions = {k: replay(requests, k) for k in VARIANTS}
    for r, (_, codes) in zip(requests, versions["compat"], strict=True):
        require(codes == r.previous, "disabled path must match all earlier actions")
    save(
        OUTPUT,
        {
            "input": check,
            "documents": [r.description() for r in requests],
            "runs": {k: v for k, v in versions.items() if k != "compat"},
        },
    )


def summary(items, stage):
    totals = Counter()
    for r in items:
        stats = Counter()
        for (grade, detail, _, _other), code in zip(r["observed"], r[stage], strict=True):
            require(type(code) is int and code in (0, 1, 2), "wrong decision")
            label = "A" if grade in "AP" else ("U" if grade == "U" else "R")
            totals[label] += 1
            totals["n"] += 1
            ok = code != 1
            stats["risk"] += ok and label == "R"
            stats["unknown"] += ok and grade == "U"
            stats["useful"] += ok and grade == "A"
            totals["miss"] += ok and label == "R"
            totals["false"] += not ok and label == "A"
            totals["warn"] += code == 2
            for key, kind in (("T", "T"), ("C", "C"), ("actor", "主体"), ("implicit", "暗因")):
                if kind in (grade, detail):
                    totals[key] += 1
                    totals[key + "_miss"] += ok
        totals["useful"] += stats["useful"] > 0 and not (stats["risk"] or stats["unknown"])
        totals["risky"] += stats["risk"] > 0
    return {"requests": len(items), **dict(totals)}


def within(s, b):
    require(
        s["A"] == b["A"] and s["R"] == b["R"] and s["requests"] == b["requests"],
        "denominator mismatch",
    )
    return (s["false"] - b["false"]) * 100 <= 2 * s["A"]


def read():
    data = load(OUTPUT)
    rows = data["documents"]
    require(
        len(rows) == 1340
        and data["input"]
        == sha(canonical(rows))
        == "8dbbf909525a0458c57f9dacc2a60497987fd34fdfd771618fdc7442062c8952",
        "different primary input",
    )
    arms = ["original", "previous", *[v for v in VARIANTS if v != "compat"]]
    for k in arms[2:]:
        for row, (status, codes) in zip(rows, data["runs"][k], strict=True):
            require(status == "ok" or all(x == 1 for x in codes), "unexpected approval")
            row[k] = codes
    outputs = {}
    for tag in historical.PAST:
        group = [r for r in rows if r["panel"] == tag]
        outputs[tag] = {arm: summary(group, arm) for arm in arms}
        if tag in ("fourth", "fifth"):
            sample = [r for r in group if len(r["previous"]) == 1]
            outputs[tag + "_single"] = {arm: summary(sample, arm) for arm in arms}
    checks = {}
    for k in arms[2:]:
        checks[k] = {
            tag: dict(
                budget=within(v[k], v["original"]) and within(v[k], v["previous"]),
                recall=v[k]["miss"] <= v["previous"]["miss"],
                risk_requests=v[k]["risky"] <= v["previous"]["risky"],
                yield_ok=100 * (v["previous"]["useful"] - v[k]["useful"]) <= 2 * v[k]["requests"],
            )
            for tag, v in outputs.items()
        }
    return {"ledger": sha(OUTPUT.read_bytes()), "scores": outputs, "gate": checks}


def shipped(stage):
    require(__version__ == "1.68.0", "actual delivery only")
    records = list(historical.study())
    old = load(OUTPUT)
    fresh = [scope(r) for r in records]
    for req, pair, item in zip(records, fresh, old["documents"], strict=True):
        require(req.description() == item, "missing link")
        if stage == "previous":
            require(req.previous == pair[1], "different outcome")
        else:
            require(old["runs"][stage][req.index] == pair, "historical action changed")
    save(
        DELIVERY,
        dict(
            label=stage,
            version=__version__,
            count=len(fresh),
            outputs=sha(canonical(fresh)),
            input=sha(OUTPUT.read_bytes()),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--capture", action="store_true")
    p.add_argument("--shipping", choices=("ranked", "evidence", "isolate", "previous", "rank_only"))
    args = p.parse_args()
    if args.capture:
        collect()
    if args.shipping:
        shipped(args.shipping)
    report = read()
    if args.capture:
        save(SUMMARY, report)
    require(load(SUMMARY) == report, "different estimates")
    for k, v in report["scores"].items():
        print(k, {m: [x["miss"], x["false"], x["risky"], x["useful"]] for m, x in v.items()})
