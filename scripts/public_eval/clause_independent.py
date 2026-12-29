"""Check speaker sensitivity and consensus coverage without replacing any primary votes."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from meeting_agent.studio.entailment import REVISION, TOKENIZER, WEIGHTS, LocalEntailment
from scripts.public_eval import clause_gate as gate
from scripts.public_eval import clause_ledger as ledger
from scripts.public_eval import clause_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_triage import PIN, opinion

PLAN = PUBLIC / "clause-independent-plan.md"
VOTES = PUBLIC / "clause-third.json"
OUT = PUBLIC / "clause-independent.json"


def versions(row):
    cited = [(s, t) for j, (s, t) in enumerate(row["turns"], 1) if j in row["refs"]]
    require(len(cited) == len(row["refs"]) > 0, "wrong citation set")
    return (["〔" + s + "〕" + t for s, t in cited], [t for _, t in cited])


def capture(root):
    require(REVISION == PIN, "changed reader")
    cards = wire.restore()
    model = LocalEntailment(root)
    codes = ["".join(opinion(model.score(v, r["claim"])) for v in versions(r)) for r in cards]
    save(
        VOTES,
        {
            "codes": codes,
            "input": sha(canonical(cards[: -6 * wire.PAIRS])),
            "plan": sha(PLAN.read_bytes()),
            "readings": sha(wire.GRADE.read_bytes()),
            "revision": REVISION,
            "weights": WEIGHTS,
            "tokenizer": TOKENIZER,
        },
    )


def view(rows):
    c = Counter(r["third"] + r["hidden"] for r in rows)
    paired = [v for v in rows if v["third"] in "AR" and v["hidden"] in "AR"]
    eligible = [
        r | {"other": r["third"]} for r in rows if r["label"] in "AR" and r["third"] in "AR"
    ]
    counts = Counter(r["third"] for r in rows)
    return dict(
        n=len(rows),
        third=dict(counts),
        matrix=dict(c),
        paired=len(paired),
        flips=c["RA"] + c["AR"],
        definite=agreement(eligible) if eligible else None,
        dissent=sum(v["label"] != v["other"] for v in eligible),
        unanimous=sum(r["label"] == r["other"] == r["third"] and r["label"] in "AR" for r in rows),
    )


def interventions(cases, codes):
    out = defaultdict(Counter)
    for (k, side, *_), (name, pair, *_), a, b in zip(
        cases[::2], cases[1::2], codes[::2], codes[1::2], strict=True
    ):
        require(k == name and side == 0 and pair == 1, "invalid pair")
        for i, mode in enumerate(("speaker", "hidden")):
            votes = out[k + "." + mode]
            votes["pairs"] += 1
            votes["plain." + a[i]] += 1
            votes["changed." + b[i]] += 1
            votes["both"] += a[i] == "A" and b[i] == "R"
    return {k: dict(v) for k, v in out.items()}


def coverage(rows):
    agreed = [r for r in rows if r["label"] == r["other"] == r["third"] and r["label"] in "AR"]
    rated = [r | {"label": r["third"]} for r in rows if r["third"] in "AR"]
    against = [
        r for r in rows if r["label"] in "AR" and r["third"] in "AR" and r["label"] != r["third"]
    ]
    return {
        name: {
            "primary": dict(Counter(r["label"] for r in items)),
            "strategies": {k: measure(items, k) for k in gate.PRIMARY},
        }
        for name, items in (
            ("all", rows),
            ("unanimous", agreed),
            ("third_only", rated),
            ("dissent", against),
        )
    }


def report():
    replies, positions, _, _ = ledger.load_results()
    data = load(VOTES)
    ballot = load(wire.GRADE)
    codes = data["codes"]
    n = len(positions)
    require(
        data["input"] == ballot["order"]
        and data["plan"] == sha(PLAN.read_bytes())
        and data["readings"] == sha(wire.GRADE.read_bytes())
        and data["revision"] == REVISION == PIN
        and data["weights"] == WEIGHTS
        and data["tokenizer"] == TOKENIZER
        and len(codes) == n + 6 * wire.PAIRS
        and all(isinstance(s, str) and len(s) == 2 and set(s) <= set("ARUX") for s in codes),
        "invalid reader evidence",
    )
    for q in replies:
        for r in q["statements"]:
            r["third"], r["hidden"] = codes[r["slot"] - 1]
    unique = list(positions.values())
    attempts = 2 * len(codes)
    skipped = sum(v.count("X") for v in codes)
    return {
        "votes": sha(VOTES.read_bytes()),
        "attempts": attempts,
        "calls": attempts - skipped,
        "skipped": skipped,
        "controls": interventions(ballot["controls"], codes[n:]),
        "unique": view(unique),
        "kinds": {
            k: view([r for r in unique if k in (r["grade"], r["detail"], r["basis"])])
            for k in ("T", "主体", "发言", "C", "暗因", "D", "I")
        },
        "replies": coverage([v for q in replies for v in q["statements"]]),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", type=Path)
    args = p.parse_args()
    if args.capture:
        capture(args.capture)
    result = report()
    if args.capture:
        save(OUT, result)
    require(result == load(OUT), "changed third reader")
    print(result["calls"], result["unique"])
