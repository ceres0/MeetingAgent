"""Repeatability, option-order effects and probes are never part of the blind denominator."""

from collections import Counter, defaultdict

from scripts.public_eval import witness_wire as wire
from scripts.public_eval.enterprise_archive import load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.witness_gate import PAIRED
from scripts.public_eval.witness_ledger import read_entry, second


def repeated(slots, card):
    require(len(card["repeats"]) == wire.RETESTS, "wrong repeat count")
    seen = set()
    rows = []
    gap = len(slots) + wire.RETESTS + wire.CHECKS * 6
    counts = Counter()
    for slot, delay, a, b in card["repeats"]:
        require(
            type(slot) is int
            and slot in slots
            and slot not in seen
            and card["entries"][slot - 1] == a
            and type(delay) is int
            and delay >= len(slots) // 2 - 1,
            "misbound repeat",
        )
        seen.add(slot)
        gap = min(gap, delay)
        row = slots[slot]
        other = read_entry(row["turns"], row["refs"], b)
        rows.append({"label": row["label"], "other": other["label"]})
        counts["same_grade"] += a[0] == b[0]
        counts["same_basis"] += a[:2] == b[:2]
        counts["same_diagnosis"] += (a[0], a[3]) == (b[0], b[3])
        counts["same_turns"] += a[2] == b[2]
        counts["any_common_turn"] += bool(set(a[2]) & set(b[2]))
        counts["same_all"] += a == b
    return agreement(rows) | dict(counts) | {"min_gap": gap}


def known(card, readers):
    expect = wire.CHECKS * 6
    require(len(card["controls"]) == expect, "missing intervention")
    votes = readers[-expect:]
    totals = defaultdict(Counter)
    for i, (record, vote) in enumerate(zip(card["controls"], votes, strict=True)):
        name, side, entry, turns, refs = record
        require(
            side == i % 2 and name == ("voice", "aim", "citation")[i // (2 * wire.CHECKS)],
            "invalid pair",
        )
        row = read_entry(turns, refs, entry)
        second(row, vote)
        bucket = totals[name + (".edited" if side else ".plain")]
        bucket["n"] += 1
        bucket["primary_" + row["label"]] += 1
        bucket["secondary_" + row["other"]] += 1
        bucket["agree"] += row["label"] == row["other"]
        bucket["same_order"] += row["stable"]
        bucket["primary_" + row["grade"] + "_type"] += 1
    return {k: dict(v) for k, v in totals.items()}


def controls(logs):
    sample = logs["base"]
    require(len(sample["actions"]) > 0 and len(sample["actions"]) % 2 == 0, "not paired")
    result = {}
    for mode, batch in logs.items():
        require(
            batch["input"] == sample["input"]
            and [p[:2] for p in batch["actions"]] == [p[:2] for p in sample["actions"]],
            "different controls",
        )
        seq = batch["actions"]
        counter = defaultdict(Counter)
        for left, right in zip(seq[::2], seq[1::2], strict=True):
            name, side, a = left
            kind, other, b = right
            require(
                name == kind
                and name in {"voice", "aim", "citation"}
                and (side, other) == (0, 1)
                and all(type(k) is int and k in {0, 1} for k in (a, b)),
                "mixed settings",
            )
            total = counter[name]
            total["pairs"] += 1
            total["stopped_plain"] += a
            total["stopped_edited"] += b
            total["separated"] += not a and b
        require(len(counter) == 3, "missing test type")
        result[mode] = {k: dict(v) for k, v in counter.items()}
    return result


def describe(items, slots):
    card = load(wire.GRADE)
    secondary = load(wire.SECOND)
    rows = [x for x in items if x["label"] in "AR"]
    review = list(slots.values())
    explicit = [x for x in review if x["label"] in "AR"]
    shared = [r for r in rows if r["label"] == r["other"]]
    cuts = {
        "stable": [x for x in shared if x["stable"]],
        "direct": [x for x in rows if x["basis"] in "AD"],
        "not_fragment": [x for x in rows if x["grade"] != "P"],
        "reader": [x | {"label": x["other"]} for x in items],
        "unadjusted": [x | {"label": x["raw"]} for x in items],
        "deduplicated": review,
    }
    # Sensitivity includes both extremes for disputed ratings; it is not
    # another estimate of accuracy or a relabeling of the original cases.
    for value in ("A", "R"):
        cuts["unresolved_as_" + value] = [
            x if x["label"] == x["other"] else x | {"label": value} for x in items
        ]
    return {
        "whole": agreement(items),
        "explicit": agreement(rows),
        "distinct": agreement(explicit),
        "order_agrees": sum(r["stable"] for r in review),
        "zero": agreement([r | {"other": r["raw"]} for r in explicit]),
        "matrix": dict(Counter(r["label"] + r["other"] for r in items)),
        "by_type": {
            k: dict(Counter(r["other"] for r in items if k in (r["grade"], r["detail"])))
            for k in ("C", "T", "主体", "暗因")
        },
        "repeated": repeated(slots, card),
        "anchors": known(card, secondary["codes"]),
        "sensitivity": {k: {m: measure(v, m) for m in PAIRED} for k, v in cuts.items()},
    }
