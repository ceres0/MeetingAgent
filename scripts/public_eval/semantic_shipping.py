"""Check the release path on the same 256 paired first answers. No relabeling."""

import argparse

from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_replay import numbers
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_report import GRADE, REPORT, SAMPLE, TABLE, TYPES, decode, state
from scripts.public_eval.semantic_runner import HOME, save

RELEASE = PUBLIC / "semantic-shipping.json"


def record():
    old, new = [load(HOME / f"test-{k}.json") for k in ("baseline", "shipping")]
    info = load(HOME / "shipping-telemetry.json")
    require(
        info["identity"] == sha(canonical(new)) and info["version"] == "1.53.0",
        "mismatched release",
    )
    for a, b in zip(old, new, strict=True):
        require(
            all(
                a[k] == b[k]
                for k in ("id", "source", "claim", "label", "copy", "short", "attempts", "local")
            ),
            "changed response",
        )
        require(a["normal"][0] == b["normal"][0] and a["nli"][0] == b["nli"][0], "default changed")
    return {
        "nli": info,
        "reader": load(HOME / "second-cost.json"),
        "states": [[state(r[k]) for k in ("normal", "strict", "nli")] for r in new],
    }


def result(data):
    require(not load(REPORT)["activate"], "incorrect release fallback")
    items = decode(load(TABLE), load(SAMPLE), load(GRADE), load(TYPES))
    names = ("normal", "full", "optional")
    for r, vector in zip(items, data["states"], strict=True):
        for name, val in zip(names, vector, strict=True):
            require(type(val) is int and val in (0, 1, 2), "invalid decision")
            r[name] = "withhold" if val == 1 else "pass"
            r[name + "_notice"] = val == 2
        require(r["before"] == r["normal"] and r["old_nli"] == r["optional"], "unstable default")
        require(r["normal"] == "pass" or r["full"] != "pass", "release relaxed strict mode")
    require(data["nli"]["calls"] == sum(r["calls_old"] for r in items), "release cost drift")
    return {
        name: {k: numbers(rows, k) for k in names}
        for name, rows in (
            ("main", [r for r in items if r["panel"] != "past"]),
            ("past", [r for r in items if r["panel"] == "past"]),
        )
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        trial = record()
        save(RELEASE, {"trial": trial, "summary": result(trial)})
    report = load(RELEASE)
    require(result(report["trial"]) == report["summary"], "release summary changed")
    print("1.53 paired actions verified", len(report["trial"]["states"]))
