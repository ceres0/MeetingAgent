"""Attribute withdrawn statements to the first blocking check in each actual service."""

import argparse
from collections import Counter

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import balance_losses as earlier
from scripts.public_eval import round_service as service
from scripts.public_eval import round_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "round-losses.json"
MODES = {"previous": ("previous",), "candidate": service.ARMS}


def target(side):
    return PUBLIC / ("round-reasons-" + side + ".json")


def codes(actions, archive):
    """Use only this release's receipts while running on its original tree.

    Importing the full study ledger during 1.74 capture would import the
    1.75 feature extractor, which did not exist at the time.
    """
    for (status, decisions), record in zip(actions, archive, strict=True):
        for j, action in enumerate(decisions):
            require(action in (0, 1, 2), "unknown action")
            yield earlier.cause({"previous": status}, record, j) if action == 1 else None


def capture():
    side = service.PANELS[__version__]
    require(side in MODES, "only replay the exact reference and research services")
    service.check(side)
    archive = load(wire.PACK)
    require(sha(canonical(archive)) == load(wire.GRADE)["pack"], "different answer set")
    replay = load(service.target(side))
    require(
        replay["readings"] == sha(wire.GRADE.read_bytes())
        and replay["pack"] == sha(canonical(archive))
        and replay["version"] == __version__,
        "unexpected original receipt",
    )
    values = {}
    for mode in MODES[side]:
        with service.arm(mode):
            values[mode] = list(codes(replay["results"][mode]["actions"], archive["rows"]))
    save(target(side), dict(actions=sha(service.target(side).read_bytes()), reasons=values))


def reasons(rows, mode, codes):
    result = {
        k: Counter()
        for k in ("risk", "false", "unresolved", "also_early", "new_since_early", "shared_false")
    }
    for row, reason in zip(rows, codes, strict=True):
        require(
            (reason is not None) == (row[mode] == "stop"), "visible record assigned to withdrawal"
        )
        if reason is None:
            continue
        require(
            (row["state"] == "ok" and reason in claim_guard.REASONS)
            or (row["state"] in earlier.VALUE and reason == row["state"]),
            "different service stage",
        )
        label = row["label"]
        result[{"A": "false", "R": "risk", "U": "unresolved"}[label]][reason] += 1
        if label == "A":
            result["also_early" if row["old"] == "stop" else "new_since_early"][reason] += 1
            if row["other"] == "A":
                result["shared_false"][reason] += 1
    return result


def comparison(rows, info):
    earlier = info["previous"]
    result = {}
    for mode in service.ARMS:
        movements = Counter()
        labels = {}
        for i, r in enumerate(rows):
            if r["previous"] == r[mode]:
                continue
            kind = "restored" if r["previous"] == "stop" else "removed"
            tag = earlier[i] if kind == "restored" else info[mode][i]
            category = kind + "." + r["label"]
            movements[category] += 1
            labels.setdefault(category, Counter())[tag] += 1
        result[mode] = dict(transitions=movements, by_reason=labels)
    return result


def calculate():
    from scripts.public_eval import round_ledger as ledger
    from scripts.public_eval import round_report as report

    runs = ledger.load_results()[0]
    rows = [r | {"state": q["previous"]} for q in runs for r in q["statements"]]
    report_ = load(report.OUT)
    summary = {}
    all_codes = {}
    for side, modes in MODES.items():
        sample = load(target(side))
        require(
            sample["actions"] == sha(service.target(side).read_bytes())
            and set(sample["reasons"]) == set(modes),
            "wrong action sequence",
        )
        for mode in modes:
            all_codes[mode] = sample["reasons"][mode]
            counts = reasons(rows, mode, all_codes[mode])
            match = report_["scores"][mode]
            require(
                sum(counts["false"].values()) == match["false"]
                and sum(counts["risk"].values()) == match["R"] - match["miss"]
                and sum(counts["unresolved"].values()) == match["uncertain_stopped"],
                "observations do not add up",
            )
            summary[mode] = counts
    return dict(
        study=sha(report.OUT.read_bytes()),
        actions={k: sha(target(k).read_bytes()) for k in MODES},
        counts=summary,
        changes=comparison(rows, all_codes),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--write", action="store_true")
    args = p.parse_args()
    if args.capture:
        capture()
    else:
        result = calculate()
        if args.write:
            save(OUT, result)
        require(result == load(OUT), "inconsistent attribution")
        print("checked loss attribution", result["counts"]["previous"]["false"])
