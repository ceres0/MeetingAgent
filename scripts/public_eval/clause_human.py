"""Blinded local review and adjudication. This command never edits the original ratings."""

import argparse
from collections import Counter
from pathlib import Path

from scripts.public_eval import clause_gate, clause_ledger, clause_report, clause_wire
from scripts.public_eval import exchange_human as review
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save


def order(packet, seed):
    return sha(canonical([seed, packet["turns"], packet["refs"], packet["claim"]]))


def prioritize(records, rows, repeated, selected):
    # Keep every action change even when they exceed a convenient short batch.
    # The unchanged examples include difficult and easy cases, in hidden order.
    groups = [[], [], [], []]
    for record in sorted(records, key=lambda v: order(v, "include")):
        related = [rows[i] for i in record["rows"]]
        if any(r["previous"] != r[selected] or r["previous"] != r["ranked"] for r in related):
            groups[0].append(record)
        elif any(r["slot"] in repeated for r in related):
            groups[1].append(record)
        elif any(r["label"] == "U" or r["other"] != r["label"] for r in related):
            groups[2].append(record)
        else:
            groups[3].append(record)
    return groups[0] + groups[1] + groups[2][:12] + groups[3][:12]


def make_packets(private, inputs, rows):
    entries = [dict(turns=r["turns"], refs=r["refs"], claim=r["claim"], rows=[]) for r in private]
    for i, row in enumerate(rows):
        record = entries[row["slot"] - 1]
        doc = inputs[row["key"]]
        require(record["refs"] == row["refs"] and record["turns"] == doc[-1], "different evidence")
        question = clause_wire.inputs.question(doc)
        require(record.setdefault("question", question) == question, "changed question")
        record["rows"].append(i)
    require(all(r["rows"] for r in entries), "orphan claim")
    return entries


def ballots(audit):
    replies, unique, _, _ = clause_ledger.load_results()
    rows = [r for q in replies for r in q["statements"]]
    originals = clause_wire.restore()[: len(unique)]
    documents = load(clause_wire.inputs.DATA)
    group = make_packets(originals, documents, rows)
    if audit:
        repeat = {pos for pos, _, a, b in load(clause_wire.GRADE)["repeats"] if a != b}
        group = prioritize(group, rows, repeat, load(clause_report.OUT)["selected"])
    return sorted(
        group, key=lambda v: order(v, "clause-audit" if audit else "clause-complete")
    ), rows


def combine(records, rows, values):
    # Include repeated occurrences of a statement once per actual service output,
    # without introducing AI tags for anything outside the adjudicated set.
    result = []
    for group, v in zip(records, values, strict=True):
        for i in group["rows"]:
            result.append(
                rows[i]
                | {
                    "label": review.safety_label(v["code"]),
                    "grade": v["code"],
                    "basis": v["basis"],
                    "detail": v["subtype"],
                }
            )
    return {
        "votes": len(values),
        "occurrences": len(result),
        "by_source": dict(Counter(r["source"] for r in result)),
        "strategies": {k: stats(result, k) for k in clause_gate.ALL},
    }


def resolve(records, rows, ratings, adjudication, folder):
    x, y = ratings
    require(not x.samefile(y), "use separate files for the two reviewers")
    form = review.pack(records, True)
    a, b = review.marks(form, x), review.marks(form, y)
    pending = review.disputed(a, b)
    out = {"initial": review.agreement_record(a, b), "identical": a == b, "disputed": len(pending)}
    if pending:
        subset = review.pack([records[i] for i in pending], True)
        if not adjudication:
            name = "clause-dispute-" + subset["fingerprint"][:12] + ".json"
            save(folder / name, subset)
            return out | {"needs_separate_review": name}
        require(
            not any(p.samefile(adjudication) for p in ratings), "use a separate adjudication file"
        )
        for i, v in zip(pending, review.marks(subset, adjudication), strict=True):
            a[i] = v
    else:
        require(not adjudication, "no disputes to adjudicate")
    return out | {"resolved": combine(records, rows, a)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ratings", nargs=2, type=Path)
    p.add_argument("--audit", action="store_true")
    p.add_argument("--adjudication", type=Path)
    a = p.parse_args()
    packets, rows = ballots(a.audit)
    print(len(packets), "selected review only" if a.audit else "complete slate")
    if not a.ratings:
        require(not a.adjudication, "two independent files required")
        dest = clause_wire.HOME / ("audit.json" if a.audit else "independent.json")
        save(dest, review.pack(packets, True))
        print(dest.name)
        return
    print(resolve(packets, rows, a.ratings, a.adjudication, clause_wire.HOME))


if __name__ == "__main__":
    main()
