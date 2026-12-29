"""Prepare a blinded, local diagnostic for human review. Requires the private first replies."""

import argparse
from pathlib import Path

from scripts.public_eval import exchange_human as review
from scripts.public_eval import witness_ledger
from scripts.public_eval import witness_wire as wire
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_triage import VOTES, report


def slate(packets, cases, repeats):
    def key(p, seed="risk"):
        return sha(canonical([seed, p["turns"], p["refs"], p["claim"]]))

    groups = [[], [], [], []]
    for p in sorted(packets, key=key):
        rows = [cases[i] for i in p["rows"]]
        changed = any(r["candidate"] != r["current"] or r["current"] != r["base"] for r in rows)
        dispute = any(
            r["label"] != r["other"]
            or r["label"] == "U"
            or r["third"] in "AR"
            and r["third"] != r["label"]
            for r in rows
        )
        relevant = any(r["grade"] == "T" or r["detail"] == "暗因" for r in rows)
        repeat = any(r["slot"] in repeats for r in rows)
        bucket = 0 if changed or repeat else 1 if dispute and relevant else 2 if dispute else 3
        groups[bucket].append(p)
    # Reserve matched controls even if all of the first three groups fill.
    batch = groups[0][:10] + groups[1][:12] + groups[2][:4] + groups[3][:6]
    used = {key(x) for x in batch}
    for category in groups:
        for p in category:
            if len(batch) >= 32:
                break
            digest = key(p)
            if digest not in used:
                batch.append(p)
                used.add(digest)
    return sorted(batch, key=lambda p: key(p, "order"))


def prepare():
    report()
    packets = review.prepared("witness")
    votes = load(VOTES)["codes"]
    private = wire.confirm()
    require(
        sha(canonical([r["key"] for r in private])) == load(VOTES)["input"], "different statements"
    )
    entries = [
        r | {"third": votes[r["slot"] - 1]}
        for reply in witness_ledger.results()[0]
        for r in reply["statements"]
    ]
    repeats = {pos for pos, _, a, b in load(wire.GRADE)["repeats"] if a != b}
    return slate(packets, entries, repeats)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ratings", type=Path, nargs=2)
    p.add_argument("--adjudication", type=Path)
    a = p.parse_args()
    selected = prepare()
    sheet = review.pack(selected, True)
    dest = wire.HOME / "triage.json"
    save(dest, sheet)
    print(len(selected), "cases, selected to audit; never project onto the population")
    if not a.ratings:
        require(a.adjudication is None, "two first readings required")
        return
    x, y = a.ratings
    require(not x.samefile(y), "use two different files")
    left, right = review.marks(sheet, x), review.marks(sheet, y)
    print(
        "initial agreement",
        review.agreement_record(left, right),
        "identical ballots",
        left == right,
    )
    pending = review.disputed(left, right)
    if pending:
        form = review.pack([selected[i] for i in pending], True)
        save(wire.HOME / ("triage-dispute-" + form["fingerprint"][:12] + ".json"), form)
        if a.adjudication is None:
            print("needs separate blind review", len(pending))
            return
        require(
            not any(a.adjudication.samefile(k) for k in a.ratings),
            "independent arbitration required",
        )
        for i, new in zip(pending, review.marks(form, a.adjudication), strict=True):
            left[i] = new
    print("selected panel only", review.results(selected, left, "witness"))


if __name__ == "__main__":
    main()
