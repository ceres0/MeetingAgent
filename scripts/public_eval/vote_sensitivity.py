"""Post-hoc sensitivity to default direction. Reuse observations, never re-fit the router."""

import argparse
import json
import random
from collections import defaultdict

from meeting_agent.studio.inquiry import direction
from scripts.public_eval.blind_sources import PUBLIC, load
from scripts.public_eval.tool_votes import BANKS, CORPUS, SERIES, digest

OUT = PUBLIC / "vote-sensitivity.json"
CONTROLS = ("rule", "first_if_unsure", "first_if_empty", "local", "model", "both")


def group(team, original):
    rows = load(CORPUS / f"votes-{team}.json")
    if digest(str([row["id"] for row in rows])) != original[team]["input"]:
        raise ValueError("mismatched questions")
    for row in rows:
        goal = BANKS[team][row["family"]][row["direction"]]
        unclear = not direction(goal)
        # Both reads were measured separately on every query. Only reuse
        # the fixed earliest read when the stated policy would choose it.
        row["first_if_unsure"] = row["first"] if unclear else row["rule"]
        row["first_if_empty"] = row["first"] if row["local"]["empty"] else row["local"]
        if int(unclear) != row["auto"]["calls"]:
            raise ValueError("opportunity differs from measured automatic policy")
    return rows


def analyze(arms, policy):
    rng = random.Random(261227)
    changed = []
    clusters = []
    for rows in arms:
        family = defaultdict(list)
        for row in rows:
            delta = row["auto"]["hit"] - row[policy]["hit"]
            family[row["family"]].append(delta)
            changed.append(delta)
        if len(family) != 24 or {len(v) for v in family.values()} != {4}:
            raise ValueError("each prompt pair has two repetitions per direction")
        clusters.append([sum(g) for _, g in sorted(family.items())])
    n = len(changed)
    draw = sorted(
        100 * sum(sum(rng.choices(block, k=len(block))) for block in clusters) / n
        for _ in range(4000)
    )
    return {
        "clusters": sum(map(len, clusters)),
        "n": n,
        "automatic": sum(row["auto"]["hit"] for rows in arms for row in rows),
        "reference": sum(row[policy]["hit"] for rows in arms for row in rows),
        "gain": changed.count(1),
        "loss": changed.count(-1),
        "delta_pp": round(100 * sum(changed) / n, 2),
        "paired_interval_pp": [round(draw[100], 2), round(draw[3900], 2)],
    }


def build():
    runs = load(PUBLIC / "tool-votes.json")
    rows = {k: group(k, runs) for k in SERIES}
    return {
        scope: {
            arm: analyze([rows[k] for k in SERIES if scope in ("all", k)], arm) for arm in CONTROLS
        }
        for scope in ("all", *SERIES)
    }


def check(data):
    original = load(PUBLIC / "tool-votes.json")
    for scope in ("all", *SERIES):
        banks = [original[k]["arms"] for k in SERIES if scope in ("all", k)]
        assert set(data[scope]) == set(CONTROLS)
        for arm, r in data[scope].items():
            assert r["clusters"] * 4 == r["n"] == len(banks) * 96
            assert r["automatic"] == sum(v["auto"]["hit"] for v in banks)
            if arm in banks[0]:
                assert r["reference"] == sum(v[arm]["hit"] for v in banks)
            assert r["gain"] - r["loss"] == r["automatic"] - r["reference"]
            assert r["delta_pp"] == round(100 * (r["gain"] - r["loss"]) / r["n"], 2)
            lo, hi = r["paired_interval_pp"]
            assert -100 <= lo <= r["delta_pp"] <= hi <= 100
            if scope == "all":
                for key in ("reference", "automatic", "gain", "loss", "n"):
                    assert r[key] == sum(data[k][arm][key] for k in SERIES)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    result = build() if args.write else load(OUT)
    check(result)
    if args.write:
        OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print("Checked prompt-family resampling and alternative fixed defaults.")
