"""Replay reversible speaker renaming on the independent eighth cohort."""

import argparse
from collections import Counter

from meeting_agent import __version__
from scripts.public_eval import balance_service as run
from scripts.public_eval.anchor_aliases import effects, variants
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PLAN = PUBLIC / "balance-candidate.md"
OUT = PUBLIC / "balance-aliases.json"
MODES = {"previous": ("previous",), "candidate": (*run.ARMS, "uniform", "uniform_high")}


def path(side):
    return PUBLIC / ("balance-alias-" + side + ".json")


def capture():
    side = run.PANELS[__version__]
    require(side in MODES, "only on reference and research snapshots")
    run.check(side)
    control = load(run.target(side))
    original = load(run.HOME / "cross-pack.json")
    votes = load(run.GRADE)
    order = load(PUBLIC / "balance-sample.json")["schedule"]
    require(sha(canonical(original)) == votes["pack"] == control["pack"], "changed prompts")
    sheet = []
    for i, (r, (_, items)) in enumerate(zip(original["rows"], votes["requests"], strict=True)):
        if order[i // 2][0] == "company":
            continue
        mask, rendered = variants(r) if items else ("no_claim", [])
        scores = {}
        if rendered:
            for mode in MODES[side]:
                with run.arm(mode):
                    compare = [run.engine.one(x, len(items), mode) for x in [r, *rendered]]
                require(control["results"][mode]["actions"][i] == compare[0], "different baseline")
                scores[mode] = compare[1:]
        sheet.append([i, mask, scores])
    save(path(side), dict(side=side, study=sha(run.target(side).read_bytes()), items=sheet))
    print(side, len(sheet), sum(bool(t[2]) for t in sheet))


def report():
    from scripts.public_eval import balance_ledger

    answers = balance_ledger.load_results()[0]
    order = [i for i, r in enumerate(answers) if r["record"]["source"] != "company"]
    skip = Counter()
    results = {}
    identity = None
    n = 0
    for side, modes in MODES.items():
        values = load(path(side))
        require(
            values["side"] == side and values["study"] == sha(run.target(side).read_bytes()),
            "wrong version",
        )
        items = values["items"]
        require(order == [v[0] for v in items], "missing source")
        binding = sha(canonical([v[:2] for v in items]))
        require(identity is None or binding == identity, "different assignment")
        identity = binding
        for mode in modes:
            parts = {}
            for k, form in enumerate(("rotated", "names")):
                observed = []
                explicit = []
                for i, mask, data in items:
                    records = answers[i]["statements"]
                    if not data:
                        require(
                            mask
                            in (
                                "no_claim",
                                "labels",
                                "someone_else",
                                "collision",
                                "bare",
                                "ambiguous",
                                "question",
                            )
                            and (not records) == (mask == "no_claim"),
                            "invalid skip",
                        )
                        if side == "previous" and not k:
                            skip[mask] += 1
                        continue
                    require(
                        records and set(data) == set(modes) and len(data[mode]) == 2,
                        "unpaired strategy",
                    )
                    status, codes = data[mode][k]
                    require(
                        status == answers[i][mode]
                        or status
                        in (
                            "unverified_relation",
                            "unverified_number",
                            "unverified_quantity",
                            "invalid_citation",
                            "ok",
                        ),
                        "unknown state",
                    )
                    balance_ledger.previous.check_action(status, codes, answers[i])
                    if not k and side == "previous":
                        n += 1
                    for row, flag, code in zip(records, mask, codes, strict=True):
                        require(type(flag) is bool, "not a claim indicator")
                        pair = (
                            row | {"original": row[mode], "notice": row[mode + "_notice"]},
                            code,
                        )
                        observed.append(pair)
                        if flag:
                            explicit.append(pair)
                parts[form] = dict(all=effects(observed), mentions=effects(explicit))
            results[mode] = parts
    require(n + sum(skip.values()) == len(order), "coverage mismatch")
    return dict(
        plan=sha(PLAN.read_bytes()),
        held_out=skip,
        eligible=n,
        total=len(order),
        cases=results,
        files={s: sha(path(s).read_bytes()) for s in MODES},
        assignment=identity,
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
        data = report()
        if args.write:
            save(OUT, data)
        require(load(OUT) == data, "changed alias evidence")
        print(data["eligible"], data["total"], data["held_out"])
        for m, v in data["cases"].items():
            print(m, [(k, w["all"]["decisions"], w["all"]["changes"]) for k, w in v.items()])
