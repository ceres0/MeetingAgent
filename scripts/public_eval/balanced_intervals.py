"""Pair the two registered fixed-threshold controls by issuer, never by answer."""

import argparse

from scripts.public_eval.blind_report import interval
from scripts.public_eval.delivery_report import OUT
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

INTERVALS = PUBLIC / "balanced-intervals.json"


def paired(name):
    sample = load(PUBLIC / f"{name}-sample.json")
    tags = "".join(load(PUBLIC / f"{name}-readings.json")["primary"])
    keys = [
        (group, n)
        for group, counts in sample["groups"].items()
        for n, size in enumerate(counts["clusters"])
        for _ in range(2 * size)
    ]
    data = load(OUT)["pairs"][name]
    rows = [
        {
            "key": g,
            "label": tag,
            "daily": "blocked" if modes[0] == 1 else "pass",
            "balanced": "blocked" if modes[1] == 1 else "pass",
        }
        for g, tag, (_, _, modes, _) in zip(keys, tags, data, strict=True)
    ]
    return interval(rows, rows, "balanced", "daily") | {
        "issuers_saved": len(
            {
                r["key"]
                for r in rows
                if r["label"] == "R" and r["daily"] == "pass" and r["balanced"] != "pass"
            }
        )
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    values = {k: paired(k) for k in ("selective", "market")}
    if p.parse_args().capture:
        save(INTERVALS, values)
    require(load(INTERVALS) == values, "issuer intervals changed")
    print(values)
