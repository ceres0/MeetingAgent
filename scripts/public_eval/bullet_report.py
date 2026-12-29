"""Recount actual visible statements separately from the preregistered single-answer task."""

import argparse
from collections import Counter

from scripts.public_eval import bullet_wire as wire
from scripts.public_eval import link_ledger, link_wire
from scripts.public_eval.blind_report import interval
from scripts.public_eval.bullet_service import INVALID, VERSIONS
from scripts.public_eval.cross_report import set_mode, validate_reading
from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_report import agreement
from scripts.public_eval.semantic_runner import save

RESULT = PUBLIC / "bullet-evaluation.json"
STAGED = PUBLIC / "bullet-comparison.json"


def verified_pairs(records, extra, other):
    require(
        extra["previous"] == sha(link_wire.GRADE.read_bytes())
        and other["first"] == sha(wire.READINGS.read_bytes())
        and other["threshold"] == 1.75
        and len(other["codes"]) == len(extra["entries"]) == 284
        and other["cost"]["calls"] == 568,
        "unmatched blind lists",
    )
    assigned = {}
    out = []
    for i, (record, refs) in enumerate(zip(records, extra["requests"], strict=True)):
        n = len(refs)
        require(
            (record["state"] == "ok" and n == 1)
            or (record["state"] == "multiple" and 2 <= n <= 8)
            or (record["state"] == "format" and not n),
            "unrecorded response",
        )
        statements = []
        for pos, citations in refs:
            require(
                type(pos) is int
                and pos
                and type(citations) is list
                and 1 <= len(citations) <= 5
                and all(type(k) is int and 1 <= k <= record["turns"] for k in citations)
                and sorted(set(citations)) == citations,
                "bad links",
            )
            clause = dict(
                refs=citations,
                state="ok",
                key=record["key"],
                turns=record["turns"],
                model=record["model"],
            )
            if pos < 0:
                original = records[-1 - pos]
                require(
                    original["key"] == record["key"]
                    and original["state"] == "ok"
                    and sorted(original["refs"]) == citations,
                    "unmatched shared labels",
                )
                for k in ("basis", "label", "grade", "detail", "other"):
                    clause[k] = original[k]
            else:
                require(n > 1 and pos <= len(extra["entries"]), "unknown item")
                assigned.setdefault(pos, (i // 2, citations))
                require(assigned[pos] == (i // 2, citations), "mixed sources")
                grade, basis, turns, detail = extra["entries"][pos - 1]
                validate_reading(clause, [grade, basis, turns])
                require(detail in GROUPS.get(grade, ("",)), "unknown subtype")
                votes = other["codes"][pos - 1]
                require(
                    len(votes) == 4 and votes[1] in ("A", "R") and set(votes) <= set("ARU"),
                    "invalid votes",
                )
                clause.update(other=votes[1], detail=detail)
            statements.append(clause)
        out.append({"record": record, "statements": statements})
    require(
        len(assigned) == 284
        and Counter(len(p["statements"]) for p in out) == {0: 8, 1: 189, 2: 112, 3: 14, 4: 5},
        "missing statement",
    )
    return out


def apply(answers, version, stage):
    record = load(PUBLIC / f"bullet-{stage}.json")
    require(
        record["input"] == load(link_wire.GRADE)["pack"]
        and record["grades"] == sha(wire.READINGS.read_bytes())
        and record["version"] == version,
        "unknown baseline",
    )
    for r, (status, codes) in zip(answers, record["entries"], strict=True):
        items = r["statements"]
        require(
            (status == "ok" and items) or (status in INVALID and all(x == 1 for x in codes)),
            "inconsistent refusal",
        )
        r[stage] = status
        for item, action in zip(items, codes, strict=True):
            set_mode(item, stage, action)
        if len(items) == 1 and stage != "release":
            require(
                items[0][stage] == r["record"][stage]
                and items[0][stage + "_notice"] == r["record"][stage + "_notice"],
                "different result on an original single statement",
            )


def rollup(answers, stage):
    totals = Counter()
    totals["requests"] = len(answers)
    for r in answers:
        items = r["statements"]
        visible = [v for v in items if v[stage] == "pass"]
        problem = any(v["label"] == "R" for v in visible)
        useful = any(v["grade"] == "A" for v in visible)
        affected = any(v["label"] == "R" for v in items)
        supported = sum(v["label"] == "A" for v in items)
        totals["with_risk"] += affected
        totals["risk_visible"] += problem
        totals["any_visible"] += bool(visible)
        totals["useful_visible"] += useful
        totals["only_supported_and_useful"] += useful and all(v["label"] == "A" for v in visible)
        totals["unknown_visible"] += any(v["label"] == "U" for v in visible)
        totals["mixed_reply"] += bool(affected and supported)
        totals["mixed_after"] += bool(problem and any(v["label"] == "A" for v in visible))
        totals["whole_failed"] += r[stage] != "ok"
        totals["supported_lost_on_error"] += supported if r[stage] != "ok" else 0
        totals["all_held_after_validation"] += bool(not visible and r[stage] == "ok")
        totals["some_held"] += 0 < len(visible) < len(items)
    return dict(totals)


def describe(answers, modes):
    items = [v for p in answers for v in p["statements"]]
    paired = [v for v in items if v["label"] in ("R", "A")]
    return {
        "statements": {s: stats(items, s) for s in modes},
        "requests": {s: rollup(answers, s) for s in modes},
        "agreement": agreement(items),
        "explicit": agreement(paired),
        "secondary": {s: measure([v | {"label": v["other"]} for v in items], s) for s in modes},
        "error_codes": {s: dict(Counter(p[s] for p in answers if p[s] != "ok")) for s in modes},
    }


def results(shipping=False):
    data = link_ledger.data()
    main = load(wire.READINGS)
    cases = verified_pairs(data, main, load(wire.SECOND))
    modes = [s for v, s in VERSIONS.items() if s != "release" or shipping]
    for v, s in VERSIONS.items():
        if s in modes:
            apply(cases, v, s)
    if shipping:
        selection = load(PUBLIC / "link-evaluation.json")["release"]
        for c in cases:
            require(
                c["release"] == c[selection]
                and all(r["release"] == r[selection] for r in c["statements"]),
                "unexpected change on original list",
            )
    sets = {
        "all": cases,
        "single": [c for c in cases if len(c["statements"]) == 1],
        "multiple": [c for c in cases if len(c["statements"]) > 1],
        "small": [c for c in cases if c["record"]["model"] == "small"],
        "large": [c for c in cases if c["record"]["model"] == "large"],
    }
    output = {k: describe(scope, modes) for k, scope in sets.items()}
    intervals = {}
    for name in ("all", "multiple"):
        expanded = [r for c in sets[name] for r in c["statements"]]
        expanded.extend(
            {"key": c["record"]["key"], "label": "U"} for c in sets[name] if not c["statements"]
        )
        intervals[name] = {k: interval(expanded, expanded, k, "base") for k in modes[1:]}
    inputs = [
        wire.READINGS,
        wire.SECOND,
        link_ledger.TABLE,
        *[PUBLIC / f"bullet-{s}.json" for s in modes],
    ]
    return {
        "sets": output,
        "intervals": intervals,
        "sources": {p.stem: sha(p.read_bytes()) for p in inputs},
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--release", action="store_true")
    a = p.parse_args()
    before = results()
    if a.capture:
        save(STAGED, before)
    require(before == load(STAGED), "changed list comparison")
    if a.capture:
        r = before
    else:
        r = results(True)
        if a.release:
            save(RESULT, r)
        require(r == load(RESULT), "changed full delivery")
    for name, info in r["sets"].items():
        print(
            name,
            {
                s: [
                    v["miss"],
                    v["R"],
                    v["false"],
                    v["A"],
                    info["requests"][s]["risk_visible"],
                    info["requests"][s]["only_supported_and_useful"],
                ]
                for s, v in info["statements"].items()
            },
        )


if __name__ == "__main__":
    main()
