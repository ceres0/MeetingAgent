"""Offline consistency checks. No archives, credentials, raw meetings or models required."""

import argparse
import json
import re

from scripts.public_eval.bootstrap import PUBLIC, history, load
from scripts.public_eval.collect import sha
from scripts.public_eval.replay import check_inputs

BOARD = PUBLIC.parent / "scorecard.html"
SLOT = re.compile(r'(<script id="data" type="application/json">).*?(</script>)', re.S)


def required(ok, why):
    if not ok:
        raise ValueError(why)


def reports():
    expected = check_inputs()
    paired = load("paired")
    for k in ("baseline", "candidate"):
        required(expected[k]["code"] == paired["runs"][k]["code"], "wrong version")
    totals = 0
    prompts = 0
    for domain, source in history().items():
        for split, spec in source["partitions"].items():
            pair = paired["corpora"][domain][split]
            for arm in ("baseline", "candidate"):
                sides = pair[arm]
                required(sides["records"] == spec["records"], "unpaired corpus")
                required(sides.get("queries", 0) == spec["queries"], "missing question")
                if spec["queries"]:
                    required(
                        0 <= sides["n_hit1"] <= sides["n_hit5"] <= spec["queries"], "rank count"
                    )
            if spec["queries"]:
                for k in ("hit1", "hit5"):
                    changes = pair["paired"][k]
                    required(
                        changes["n"] == sum(changes[x] for x in ("tied", "worse", "improved")),
                        "missing comparison",
                    )
                    required(
                        changes["improved"] - changes["worse"]
                        == pair["candidate"]["n_" + k] - pair["baseline"]["n_" + k],
                        "invalid transition",
                    )
            totals += spec["records"]
            prompts += spec["queries"]
    required((totals, prompts) == (7662, 3053), "recount versioned inputs")
    next_round = load("freeze-next")
    for tag, name in (("protocol", "protocol-next.md"), ("inventory", "outofsample.json")):
        required(next_round[tag] == sha(PUBLIC / name), "speech audit mismatch")
    for tag, name in (("dialogue", "press"), ("coverage", "environment")):
        frozen = load("freeze-" + tag)
        required(frozen["source"] == sha(PUBLIC / (name + ".json")), "new input drift")
        required(frozen["protocol"] == sha(PUBLIC / ("protocol-" + tag + ".md")), "protocol drift")
    required(load("release")["code"] == load("freeze-coverage")["candidate"], "release drift")
    extra = load("outofsample")["files"]
    days = {file["path"].split("-")[0] + "-" + file["path"].split("-")[1] for file in extra}
    required(
        len(extra) == len(days) == len({r["sha256"] for r in extra}) == 120,
        "duplicate monthly sample",
    )
    required(
        len(load("review-next")) == load("regression")["new_source"]["sample"],
        "incorrect review count",
    )
    models = load("models")
    required(
        sum(models["ledger"].values()) == models["attempts"] <= models["cap"], "inconsistent usage"
    )
    req = load("disclosure")["total"]
    required(
        req["records"] == req["paired"] == 865 and req["before_rows"] == req["after_rows"],
        "incomplete masking check",
    )
    return paired


def board_data():
    main = reports()
    extra = load("extensions")
    info = {}
    for split in ("test", "dev"):
        view = info[split] = {}
        for domain in ("academic", "committee", "mot", "vcsum", "natural"):
            ds = ["academic", "committee"] if domain == "natural" else [domain]
            pieces = [main["corpora"][name][split] for name in ds]
            sem = [extra["optional_cross_encoder"][split][name]["scores"] for name in ds]
            entry = view[domain] = {
                "n": sum(p["candidate"]["queries"] for p in pieces),
                "meetings": sum(p["candidate"]["records"] for p in pieces),
            }
            for key in ("hit1", "hit5"):
                movement = (
                    extra["qmsum_natural"][split]["default_vs_baseline"][key]
                    if domain == "natural"
                    else pieces[0]["paired"][key]
                )
                counts = [
                    sum(p[arm]["n_" + key] for p in pieces) for arm in ("baseline", "candidate")
                ]
                counts.append(sum(x["n_" + key] for x in sem))
                required(
                    counts[1] - counts[0] == movement["improved"] - movement["worse"],
                    "bad cross-source aggregate",
                )
                entry[key] = {
                    "counts": counts,
                    "delta": movement["delta"],
                    "ci": movement["percentile_95"],
                    "movement": [movement[k] for k in ("improved", "tied", "worse")],
                }
    tests = load("release")["comparisons"]
    risk = {
        name: [
            {k: tests[name][arm][k] for k in ("n", "five", "controls", "abstained")}
            for arm in ("candidate", "cautious")
        ]
        for name in ("test", "environment")
    }
    return {"evidence": info, "risk": risk}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--refresh", action="store_true")
    args = p.parse_args()
    encoded = json.dumps(board_data(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    before = BOARD.read_text(encoding="utf-8")
    updated, n = SLOT.subn(lambda m: m[1] + encoded + m[2], before)
    required(n == 1, "missing chart data")
    if args.refresh:
        BOARD.write_text(updated, encoding="utf-8")
    else:
        required(before == updated, "stale charts; use --refresh")
    print("Verified frozen inputs, aggregate counts, transitions and chart data.")


if __name__ == "__main__":
    main()
