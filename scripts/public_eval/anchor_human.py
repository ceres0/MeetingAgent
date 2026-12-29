"""Two counterbalanced local reading forms and blind resolution of substantive disagreements."""

import argparse
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import (
    anchor_boundaries,
    anchor_gate,
    anchor_ledger,
    anchor_report,
    anchor_wire,
)
from scripts.public_eval import clause_human as study
from scripts.public_eval import exchange_human as review
from scripts.public_eval.enterprise_archive import load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save


def choose(packets, rows, chosen, uncertain):
    """Diagnostic sample only. Include all decision changes, plus a fixed set of controls."""
    focused = []
    conflicts = []
    same = []
    for packet in sorted(packets, key=lambda x: study.order(x, "anchor-audit")):
        part = [rows[j] for j in packet["rows"]]
        if any(
            r["previous"] != r[chosen] or r["previous"] != r["aligned"] or r["key"] in uncertain
            for r in part
        ):
            focused.append(packet)
        elif any(r["label"] != r["other"] for r in part):
            conflicts.append(packet)
        else:
            same.append(packet)
    return focused + conflicts[:12] + same[:12]


def prepare(audit):
    answers, unique, _, _ = anchor_ledger.load_results()
    rows = [v for r in answers for v in r["statements"]]
    raw = anchor_wire.restore()[: len(unique)]
    with anchor_wire.study():
        records = study.make_packets(raw, load(anchor_wire.inputs.DATA), rows)
    if audit:
        records = choose(
            records, rows, load(anchor_report.OUT)["selected"], anchor_boundaries.verify()
        )
    require(len(records) > 1, "too few records")
    return records, rows


def shuffle(records, kind):
    return sorted(
        range(len(records)), key=lambda i: study.order(records[i], "anchor/reader/" + kind)
    )


def pages(packets, kind):
    # Identical text and task, but no common row numbers for the two reviewers.
    order = shuffle(packets, kind)
    duplicates = {i for i in shuffle(packets, "repeated/" + kind)[: min(len(order) // 8, 16)]}
    inject = {}
    for i, v in enumerate(order):
        if v in duplicates:
            inject.setdefault((i + len(order) // 2) % len(order), []).append(v)
    roster = [u for i, k in enumerate(order) for u in (k, *inject.get(i, []))]
    return review.pack([packets[i] for i in roster], True), roster


def read(packets, kind, path):
    form, ids = pages(packets, kind)
    seen = {}
    a, b = [], []
    for i, entry in zip(ids, review.marks(form, path), strict=True):
        if i in seen:
            a.append(seen[i])
            b.append(entry)
        else:
            seen[i] = entry
    require(len(seen) == len(packets), "lost packet")
    return [seen[i] for i in range(len(packets))], review.agreement_record(a, b)


def resolve(packets, rows, pair, third, folder):
    x, y = pair
    require(not x.samefile(y), "duplicate path")
    left, t1 = read(packets, "one", x)
    right, t2 = read(packets, "two", y)
    missing = review.disputed(left, right)
    result = dict(
        initial=review.agreement_record(left, right),
        repeat=[t1, t2],
        identical=left == right,
        adjudications=len(missing),
    )
    if missing:
        # Never disclose the original ballots, the model or the actions. Mix
        # a small stable subset into the new slate, but only resolve disputes.
        disputed = set(missing)
        decoys = [i for i in shuffle(packets, "mix") if i not in disputed][: min(8, len(missing))]
        subset = [i for i in shuffle(packets, "resolve") if i in disputed or i in decoys]
        ballot = review.pack([packets[i] for i in subset], True)
        name = "resolve-" + ballot["fingerprint"][:12] + ".json"
        if not third:
            save(folder / name, ballot)
            return result | {"needs_separate_review": name}
        require(not any(p.samefile(third) for p in pair), "independent adjudication required")
        checked = review.marks(ballot, third)
        result["comparison_cases"] = len(decoys)
        result["comparison_agree"] = sum(
            left[i] == m for i, m in zip(subset, checked, strict=True) if i in decoys
        )
        for i, mark in zip(subset, checked, strict=True):
            if i in disputed:
                left[i] = mark
    else:
        require(not third, "no pending arbitration")
    with patch.object(study.clause_gate, "ALL", anchor_gate.METHODS):
        combined = study.combine(packets, rows, left)
    return result | {"resolved": combined}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--ratings", nargs=2, type=Path)
    parser.add_argument("--adjudication", type=Path)
    a = parser.parse_args()
    packets, rows = prepare(a.audit)
    print(len(packets), "selected diagnostic only" if a.audit else "complete roster")
    if not a.ratings:
        require(not a.adjudication, "first readers required")
        for key in ("one", "two"):
            name = ("audit-" if a.audit else "review-") + key + ".json"
            form, _ = pages(packets, key)
            save(anchor_wire.HOME / name, form)
            print(name, len(form["entries"]))
        return
    print(resolve(packets, rows, a.ratings, a.adjudication, anchor_wire.HOME))


if __name__ == "__main__":
    main()
