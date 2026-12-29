"""Repeat, intervention, reader-order and sensitivity checks. No relabeling."""

from collections import Counter

from scripts.public_eval import link_wire as wire
from scripts.public_eval.cross_report import validate_reading
from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.link_service import VERSIONS
from scripts.public_eval.owner_metrics import PRIMARY
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save

PAIRS = PUBLIC / "link-probes.json"


def label(grade):
    return "A" if grade in ("A", "P") else "R" if grade in ("C", "O", "T", "S") else "U"


def repeated(rows, card, primary):
    require(
        card["grades"] == sha(wire.GRADE.read_bytes())
        and len(card["repeats"]) == wire.RETESTS
        and len(card["controls"]) == wire.CHECKS * 4
        and card["count"] == primary["unique"] + wire.RETESTS + wire.CHECKS * 4,
        "unexpected slate size",
    )
    pairs = []
    minimum = card["count"]
    used = set()
    score = Counter()
    for slot, gap, a, b in card["repeats"]:
        require(
            0 <= slot < len(rows) and slot not in used and gap >= primary["unique"] // 2 - 1,
            "repeated slot",
        )
        used.add(slot)
        minimum = min(minimum, gap)
        row = rows[slot]
        require(
            a == [*primary["grades"][slot], row["detail"]] and a[0] != "X", "changed first label"
        )
        validate_reading(dict(row), b[:3])
        require(len(b) == 4 and b[3] in GROUPS.get(b[0], ("",)), "repeat subtype")
        pairs.append({"label": label(a[0]), "other": label(b[0])})
        score["same_grade"] += a[0] == b[0]
        score["same_basis"] += a[:2] == b[:2]
        score["same_diagnosis"] += (a[0], a[3]) == (b[0], b[3])
        score["same_turns"] += a[2] == b[2]
        score["overlap"] += bool(set(a[2]) & set(b[2]))
        score["same_all"] += a == b
    return (
        agreement(pairs)
        | dict(score)
        | {"min_gap": minimum, "matrix": dict(Counter(r["label"] + r["other"] for r in pairs))}
    )


def anchor_marks(card):
    control = load(wire.CONTROL)
    grades = card["controls"]
    require(
        control["primary"] == sha(wire.REPEAT.read_bytes())
        and control["cost"]["calls"] == 2 * len(grades),
        "changed control reader",
    )
    checks = {}
    for i, ((name, side, judgment), votes) in enumerate(zip(grades, control["codes"], strict=True)):
        require(
            side == i % 2
            and name == ("voice" if i < wire.CHECKS * 2 else "aim")
            and len(votes) == 4
            and votes[1] in ("R", "A")
            and set(votes) <= set("ARU"),
            "invalid control pair",
        )
        require(
            len(judgment) == 4
            and judgment[0] in ("A", "P", "T", "C", "S", "O", "U")
            and judgment[3] in GROUPS.get(judgment[0], ("",)),
            "invalid control reading",
        )
        hits = checks.setdefault(name + (".edited" if side else ".plain"), Counter())
        hits["n"] += 1
        hits["primary_" + label(judgment[0])] += 1
        hits["secondary_" + votes[1]] += 1
        hits["both_risk"] += label(judgment[0]) == votes[1] == "R"
        hits["target"] += judgment[0] == ("T" if name == "voice" else "C")
    return {k: dict(v) for k, v in checks.items()}


def readers(rows):
    items = [r for r in rows if r["state"] == "ok"]
    explicit = [r for r in items if r["label"] != "U"]
    card = load(wire.REPEAT)
    types = {
        k: Counter(r["other"] for r in items if k in (r["grade"], r["detail"]))
        for k in sorted({v for r in items for v in (r["grade"], r["detail"]) if v})
    }
    result = agreement(items) | {
        "matrix": dict(Counter(v["label"] + v["other"] for v in items)),
        "explicit": agreement(explicit),
        "by_grade": {k: dict(v) for k, v in types.items()},
        "retest": repeated(rows, card, load(wire.GRADE)),
        "control": anchor_marks(card),
        "stable": sum(r["stable"] for r in items),
    }
    sensitivity = {}
    for name, subset in (
        ("raw", [r | {"label": r["raw"]} for r in items]),
        ("secondary", [r | {"label": r["other"]} for r in items]),
        ("stable", [r for r in explicit if r["other"] == r["label"] and r["stable"]]),
        ("direct", [r for r in items if r["basis"] in ("A", "D")]),
        ("useful", [r for r in items if r["grade"] != "P"]),
    ):
        sensitivity[name] = {m: measure(subset, m) for m in PRIMARY}
    return result, sensitivity


def prepare():
    require(wire.GRADE.exists(), "read answers before preparing control runs")
    samples = [
        [k, p["key"], side == 0, p["claim"], p["refs"], p["turns"]]
        for k, side, p in wire.probes(load(wire.DATA))
    ]
    save(wire.HOME / "link-probes.json", samples)
    return samples


def capture():
    samples = prepare()
    trial = {"input": sha(canonical(samples)), "kind": [v[0] for v in samples[::2]], "states": {}}
    for version, stage in VERSIONS.items():
        record = load(wire.HOME / f"test-audit-{version}.json")
        require(
            record["data"] == trial["input"]
            and [s[0] for s in record["outcomes"]] == [s[0] for s in samples],
            "different controlled inputs",
        )
        trial["states"][stage] = [v for _, v in record["outcomes"]]
    save(PAIRS, trial)


def check_controls(selected):
    trial = load(PAIRS)
    kinds = trial["kind"]
    n = load(wire.SAMPLE)["n"]
    require(
        set(trial["states"]) == set(VERSIONS.values())
        and set(kinds) == {"voice", "aim"}
        and all(wire.CHECKS <= kinds.count(k) <= n for k in ("voice", "aim")),
        "coverage",
    )
    require(
        [x == "stop" for x in trial["states"]["release"]]
        == [x == "stop" for x in trial["states"][selected]],
        "unplanned change for controlled pair",
    )
    scores = {}
    for stage, values in trial["states"].items():
        require(
            len(values) == 2 * len(kinds) and set(values) <= {"pass", "warn", "stop"},
            "missing action",
        )
        for k in ("voice", "aim"):
            a = [v for j, v in enumerate(values[::2]) if kinds[j] == k]
            b = [v for j, v in enumerate(values[1::2]) if kinds[j] == k]
            scores.setdefault(stage, {})[k] = {
                "pairs": len(a),
                "original_stopped": a.count("stop"),
                "edited_stopped": b.count("stop"),
                "edited_warned": b.count("warn"),
                "both": sum(x != "stop" and y == "stop" for x, y in zip(a, b, strict=True)),
            }
    return scores


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", required=True)
    parser.parse_args()
    print("prepared interventions", len(prepare()))
