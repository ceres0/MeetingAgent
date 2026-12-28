"""Verify the shipped default and opt-in behavior against the untouched 1.46 strict run."""

import argparse
import json
from collections import Counter
from unittest.mock import patch

from meeting_agent import __version__
from scripts.public_eval import enterprise_history
from scripts.public_eval.blind_wire import replay
from scripts.public_eval.enterprise_archive import WORK
from scripts.public_eval.enterprise_replay import archived, fresh, numbers
from scripts.public_eval.enterprise_verify import (
    PUBLIC,
    expand,
    load,
    read,
    require,
    sources,
    verify_draft,
)

BATCHES = ("archive", "bridge", "sealed", "long")


def arm(stage, strict):
    events = []

    def run(src, raw, *, compact):
        notes = []

        def observe(out):
            for item in out.get("claim_advice", []):
                if item["issue"].startswith(("qualifier_", "measure_")):
                    notes.append(item["issue"])

        response = replay(src, raw, compact=compact, strict=strict, observe=observe)
        events.append(bool(notes))
        return response

    with patch.object(enterprise_history, "replay", run):
        rows = list(archived() if stage == "archive" else fresh(stage))
    return rows, events


def summary(rows):
    result = {}
    for kind in ("before", "after", "default"):
        stats = numbers(rows, kind)
        result[kind] = {
            k: stats[k]
            for k in ("miss", "false", "usable", "warned", "blocked", "uncertain_blocked", "cost")
        }
    result["extra_review"] = dict(Counter(r["label"] for r in rows if r["notified"]))
    return result


def capture(stage):
    require(__version__ == "1.47.0", "use released policy")
    base = load(WORK / f"{stage}-1.46.0-pairs.json")
    default, alerts = arm(stage, False)
    strict, other = arm(stage, True)
    require(not any(other), "strict policy leaked its candidate")
    rows = []
    for r, d, s, w in zip(base, default, strict, alerts, strict=True):
        require(
            all(r[k] == d[k] == s[k] for k in ("id", "label", "status", "copy", "short", "model")),
            "different pairs",
        )
        require(
            (r["after"], r["after_notice"]) == (s["before"], s["notice"]), "strict policy drift"
        )
        require(not w or d["before"] == "pass", "advice on an absent claim")
        rows.append(dict(r, default=d["before"], default_notice=d["notice"], notified=w))
    result = {"version": __version__, "strict_matches": len(rows), "all": summary(rows)}
    if stage == "archive":
        result["retest"] = summary([r for r in rows if r["stage"] == "retest"])
        result["six"] = summary(
            [r for r in rows if r["stage"] == "retest" and r["domain"] == "issuer"]
        )
    else:
        for name in ("default", "default_notice", "notified"):
            result[name] = "".join(
                "1" if (r[name] == "pass" if name == "default" else r[name]) else "0" for r in rows
            )
    dest = PUBLIC / f"enterprise-{stage}-1470.json"
    if dest.exists():
        require(load(dest) == result, "changed delivery")
    else:
        dest.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


def verify(stage):
    r = read(stage + "-1470")
    old = read(stage + "-1460")
    require(
        r["version"] == "1.47.0" and r["strict_matches"] == old["groups"]["all"]["before"]["n"],
        "policy population",
    )
    if stage != "archive":
        review = read(stage + "-reading")
        rows = expand(old["table"], review, sources()[stage])
        verify_draft(read(f"draft-{stage}-1470"), "1.47.0", stage, review, old["table"])
        for key in ("default", "default_notice", "notified"):
            require(set(r[key]) <= set("01") and len(r[key]) == len(rows), "policy vector")
        for i, row in enumerate(rows):
            row.update(
                default="pass" if r["default"][i] == "1" else "stop",
                default_notice=r["default_notice"][i] == "1",
                notified=r["notified"][i] == "1",
            )
            if row["notified"]:
                require(
                    row["default"] == "pass"
                    and row["default_notice"]
                    and row["after"].startswith(("qualifier_", "measure_")),
                    "unexplained reminder",
                )
        require(summary(rows) == r["all"], "mode totals")
    else:
        for key in ("all", "retest", "six"):
            for method in ("before", "after"):
                require(
                    all(old["groups"][key][method][k] == v for k, v in r[key][method].items()),
                    "archive drift",
                )
    print(stage, r["strict_matches"], r["all"]["default"], r["all"]["extra_review"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", choices=BATCHES)
    a = p.parse_args()
    for stage in [a.capture] if a.capture else BATCHES:
        if a.capture:
            capture(stage)
        verify(stage)
