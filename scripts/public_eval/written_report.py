"""Validate the original and revised line-anchored comparisons. No content files are required."""

import argparse
import json
from collections import Counter

from scripts.public_eval.account_report import KINDS
from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.handwritten import DEST, REV
from scripts.public_eval.independent_notes import VERSIONS

TARGET = PUBLIC / "written-actions.json"
INITIAL = ("baseline", "named", "ready")
EXTERNAL = ("base", "mark", "ready")
SIGNALS = ("ai", "todo", "action", "decision", "ai_control", "thin")


def source(stem):
    return json.loads((DEST / f"{stem}.json").read_text("utf-8"))


def gather():
    return {
        "scs": {k: {label: source(f"{label}-{k}") for label in INITIAL} for k in ("dev", "test")},
        "additional": {
            k: {
                "events": {v: source(f"events-{k}-{v}") for v in EXTERNAL},
                "privacy": {v: source(f"privacy-{k}-{v}") for v in ("earlier", "account", "ready")},
            }
            for k in VERSIONS
        },
        "constructed": {v: source("controls-" + v) for v in ("baseline", "named", "final")},
    }


def check(value):
    if not value:
        raise ValueError("written evidence mismatch")


def check_signals(rows, stages, n):
    before = rows[stages[0]]
    for stage in stages:
        values = rows[stage]
        check(values["files"] == n and values["turns"] == before["turns"])
        check(not values.get("unmapped"))
        for tag in SIGNALS:

            def amount(k, values=values, tag=tag):
                return values.get(tag + "_" + k, 0)

            for k in ("n", "multiple", "named"):
                check(amount(k) == before.get(tag + "_" + k, 0))
            check(amount("action") <= amount("found") <= amount("n"))
            check(amount("review") <= amount("found") <= amount("action") + amount("review"))
            check(0 <= amount("preselected") <= amount("multiple"))
            check(0 <= amount("owner") <= amount("named"))
            check(0 <= amount("decided") <= amount("n"))
            if stage == "ready":
                check(not amount("preselected"))
        check(not values.get("ai_control_action"))


def privacy(row, old):
    check(all(row[k] == old[k] for k in ("handles", "files_with_handles")))
    check(all(row[k + "_visible"] == row[k + "_affected"] == 0 for k in KINDS))


def verify(data):
    actors = Counter()
    for split, n in (("dev", 505), ("test", 365)):
        group = data["scs"][split]
        check(
            all(
                v["source"] == REV and v["inputs"] == group["baseline"]["inputs"]
                for v in group.values()
            )
        )
        check_signals({k: v["events"] for k, v in group.items()}, INITIAL, n)
        privacy(group["ready"]["privacy"], group["baseline"]["privacy"])
        actors.update(group["ready"]["events"])
    check(actors["ai_n"] == 171 and actors["ai_found"] == 168 and actors["ai_multiple"] == 53)
    counts = Counter()
    for name, version in VERSIONS.items():
        group = data["additional"][name]
        before = group["events"]["base"]
        meta = before["inventory"]
        rows = meta.get("attendance", 0) + meta["minutes"]
        check(sum(meta.values()) == {"node_tsc": 400, "wasm_notes": 930}[name])
        for table in group.values():
            for v in table.values():
                check(
                    v["input"] == before["input"]
                    and v["source"] == version
                    and v["inventory"] == meta
                )
        events = {k: v["counts"] for k, v in group["events"].items()}
        check_signals(events, EXTERNAL, rows)
        p = {k: v["counts"] for k, v in group["privacy"].items()}
        for stage in ("account", "ready"):
            privacy(p[stage], p["earlier"])
        counts.update(
            files=rows, handles=p["earlier"]["handles"], prior=p["earlier"]["preview_visible"]
        )
        for label, table in events.items():
            for k in ("n", "found", "action", "review"):
                counts[label + "_" + k] += sum(
                    table.get(tag + "_" + k, 0) for tag in ("ai", "todo", "action")
                )
    check(counts["files"] == 841 and counts["handles"] == 3557 and counts["base_n"] == 34)
    check(counts["base_found"] == 28 and counts["mark_found"] == counts["ready_found"] == 34)
    for k, expected in (("baseline", 10), ("named", 16), ("final", 0)):
        row = data["constructed"][k]
        check(row["clear"] == 6 and row["groups"] == 7)
        check(sum(v for k, v in row.items() if k.endswith("_promoted")) == expected)
    final = data["constructed"]["final"]
    check(not final["group_owner"] and final["owner"] == final["clear"])
    return dict(counts)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    d = gather() if args.write else json.loads(TARGET.read_text("utf-8"))
    summary = verify(d)
    if args.write:
        TARGET.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("paired additional records", summary)


if __name__ == "__main__":
    main()
