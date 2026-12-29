"""Check that observed daily decisions were preserved individually, not just in total."""

import argparse
from collections import Counter

from scripts.public_eval import cross_report, exchange_report, owner_report
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_wire import HOME
from scripts.public_eval.semantic_runner import save

PATH = PUBLIC / "owner-retention.json"


def observe(panels):
    old, new = (load(HOME / f"history-{k}.json") for k in ("start", "ship"))
    table = {}
    for group in ("prior", "cross"):
        reference = old[group]
        comparison = new[group]
        require(reference["input"] == comparison["input"], "history changed")
        records = []
        for (i, x), (j, y) in zip(reference["actions"], comparison["actions"], strict=True):
            require(i == j, "unpaired history")
            records.append([x, y])
        table[group] = {"input": reference["input"], "actions": records}
    rows = panels["owner"]
    table["owner"] = {
        "input": load(owner_report.wire.GRADE)["pack"],
        "actions": [[code(r, "current"), code(r, "shipped")] for r in rows],
    }
    save(PATH, table)


def code(row, method):
    return 1 if row[method] == "stop" else 2 if row[method + "_notice"] else 0


def compare(lines, actions, mode):
    changes = Counter()
    for row, (x, y) in zip(lines, actions, strict=True):
        require(
            type(x) is int
            and type(y) is int
            and x in (0, 1, 2)
            and y in (0, 1, 2)
            and (x == y or (x, y) == (0, 2)),
            "changed daily decision",
        )
        if mode in ("cross", "owner"):
            source = "candidate" if mode == "cross" else "current"
            require(x == code(row, source), "baseline mismatch")
        if mode == "owner":
            require(y == code(row, "shipped"), "incorrect delivery")
        if x != y:
            require(row["label"] != "X", "invalid candidate")
            changes[row.get("grade", row.get("kind"))] += 1
    return dict(changes)


def inspect(capture=False):
    old = exchange_report.read(exchange_report.verify(), True)
    new = owner_report.data()
    require(load(owner_report.REPORT)["release"] == "current", "reenact original release")
    owner_report.delivery(new, "current")
    panels = {
        "prior": [r for r in old if r["arm"] == "prior"],
        "cross": cross_report.read(True),
        "owner": new,
    }
    if capture:
        observe(panels)
    states = load(PATH)
    require(
        sha(canonical(states))
        == "c6a321119aa36bd7b185f60d7700fe504bec77d17194f2a93b79bceb9e749ef7",
        "different paired replay",
    )
    previous = load(PUBLIC / "owner-regression.json")
    output = {}
    for name, data in panels.items():
        key = load(owner_report.wire.GRADE)["pack"] if name == "owner" else previous[name]["input"]
        entry = states[name]
        require(entry["input"] == key, "different input")
        records = entry["actions"]
        change = compare(data, records, name)
        if name != "owner":
            for i, step in enumerate(("start", "ship")):
                observed = previous[name][step]
                require(
                    sum(t[i] == 2 for t in records) == observed["warnings"]
                    and sum(
                        t[i] == 1 and row["label"] == "A"
                        for t, row in zip(records, data, strict=True)
                    )
                    == observed["false"]
                    and sum(
                        t[i] != 1 and row["label"] == "R"
                        for t, row in zip(records, data, strict=True)
                    )
                    == observed["miss"],
                    "inconsistent counts",
                )
        output[name] = {"rows": len(data), "new_advice": change}
    print(sha(canonical(states)), output)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    inspect(p.parse_args().capture)
