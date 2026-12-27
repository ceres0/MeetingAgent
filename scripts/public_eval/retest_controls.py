"""Recheck historical tripwires. The natural long claims have no independent truth labels."""

import argparse
import json

from scripts.public_eval.blind_sources import PUBLIC, WORK, load
from scripts.public_eval.claim_report import build as claims
from scripts.public_eval.question_assertions import measure

OUT = PUBLIC / "retest-controls.json"
REVS = ("history", "prior", "final")


def run(rev):
    data = claims()
    records = data["groups"]
    q = measure()
    numbers = {
        k: {"total": v["summary"]["total"], "flagged": v["summary"]["default"]}
        for k, v in records.items()
    }
    for k in ("pairs_dev", "pairs_extra"):
        numbers[k]["original_flags"] = records[k]["groups"]["original"]["default"]
    report = {"counts": numbers, "questions": q, "pairs": data["pairs"]["fingerprint"]}
    dest = WORK / f"controls-{rev}.json"
    if dest.exists() and load(dest) != report:
        raise ValueError("unexpected control changes")
    dest.write_text(json.dumps(report))
    print(rev, numbers, q["counts"])


def check(data):
    source = load(PUBLIC / "claim-review.json")
    examples = load(PUBLIC / "question-claims.json")["release"]
    assert set(data) == set(REVS)
    for stage in REVS:
        result = data[stage]
        assert result["pairs"] == source["pairs"]
        assert result["questions"]["input"] == examples["input"]
        assert result["questions"]["counts"]["questions"] == examples["counts"]["questions"]
        for k, v in result["counts"].items():
            assert v["total"] == data["history"]["counts"][k]["total"]
            assert 0 <= v["flagged"] <= v["total"]
            assert not v.get("original_flags", 0)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", choices=REVS)
    p.add_argument("--write", action="store_true")
    a = p.parse_args()
    if a.run:
        run(a.run)
    else:
        report = (
            {rev: load(WORK / f"controls-{rev}.json") for rev in REVS} if a.write else load(OUT)
        )
        check(report)
        if a.write:
            OUT.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print("Verified historical regression controls.")
