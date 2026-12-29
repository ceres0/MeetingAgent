"""Optional third model family for label diagnostics. Its votes never alter the product."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from meeting_agent.studio.entailment import REVISION, TOKENIZER, WEIGHTS, LocalEntailment
from scripts.public_eval import witness_ledger as ledger
from scripts.public_eval import witness_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_gate import PAIRED
from scripts.public_eval.witness_report import REPORT

PLAN = PUBLIC / "witness-triage-plan.md"
VOTES = PUBLIC / "witness-independent.json"
OUT = PUBLIC / "witness-triage.json"
PIN = "8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c"


def opinion(p):
    if p is None:
        return "X"
    require(
        len(p) == 3 and all(0 <= x <= 1 for x in p) and abs(sum(p) - 1) < 0.001,
        "invalid probability",
    )
    return "A" if p[0] > 0.5 else "R" if p[2] > 0.5 else "U"


def capture(folder):
    require(REVISION == PIN, "new model")
    data = wire.confirm()
    model = LocalEntailment(folder)
    choices = []
    for row in data:
        quoted = [
            "〔" + s + "〕" + t for j, (s, t) in enumerate(row["turns"], 1) if j in row["refs"]
        ]
        require(len(quoted) == len(row["refs"]), "wrong premise length")
        scores = model.score(quoted, row["claim"])
        choices.append(opinion(scores))
    save(
        VOTES,
        dict(
            codes="".join(choices),
            input=sha(canonical([r["key"] for r in data])),
            plan=sha(PLAN.read_bytes()),
            main=sha(REPORT.read_bytes()),
            revision=REVISION,
            weights=WEIGHTS,
            tokenizer=TOKENIZER,
        ),
    )


def conditional(rows):
    c = Counter(r["third"] for r in rows)
    definite = [
        r | {"other": r["third"]} for r in rows if r["label"] in "AR" and r["third"] in "AR"
    ]
    return {
        "n": len(rows),
        "votes": dict(c),
        "definite": agreement(definite),
        "all_agree": sum(
            r["label"] == r["other"] == r["third"] and r["label"] in "AR" for r in rows
        ),
    }


def report():
    _, positions, _, _ = ledger.results()
    card = load(wire.GRADE)
    data = load(VOTES)
    n = len(positions)
    votes = data["codes"]
    require(
        data["main"] == sha(REPORT.read_bytes())
        and data["plan"] == sha(PLAN.read_bytes())
        and data["revision"] == REVISION == PIN
        and data["weights"] == WEIGHTS
        and data["tokenizer"] == TOKENIZER
        and len(votes) == n + 6 * wire.CHECKS
        and set(votes) <= set("ARUX"),
        "invalid third audit",
    )
    rows = [positions[i + 1] | {"third": v} for i, v in enumerate(votes[:n])]
    tests = defaultdict(Counter)
    for (name, side, *_), v in zip(card["controls"], votes[n:], strict=True):
        tests[name + (".edited" if side else ".plain")][v] += 1
    shared = [r for r in rows if r["label"] == r["other"] == r["third"] and r["label"] in "AR"]
    return dict(
        votes=sha(VOTES.read_bytes()),
        attempts=len(votes),
        scored=len(votes) - votes.count("X"),
        anchors={k: dict(v) for k, v in tests.items()},
        natural=conditional(rows),
        by_kind={
            k: conditional([r for r in rows if k in (r["basis"], r["detail"], r["grade"])])
            for k in ("I", "D", "T", "主体", "发言", "C", "暗因", "A", "P")
        },
        consensus={m: measure(shared, m) for m in PAIRED},
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", type=Path)
    a = p.parse_args()
    if a.capture:
        capture(a.capture)
    data = report()
    if a.capture:
        save(OUT, data)
    require(load(OUT) == data, "different third-reader report")
    print(data["scored"], "local inference", data["natural"])
