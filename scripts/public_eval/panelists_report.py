"""Recompute paired generation metrics and deployment limits without source text."""

import argparse
import random
from collections import Counter, defaultdict

from scripts.public_eval import panelists_generation as trial
from scripts.public_eval.bullet_service import INVALID
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.panelists_cards import MODES
from scripts.public_eval.panelists_replay import RUN, VOTES
from scripts.public_eval.panelists_votes import label, quality
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "panelists-evaluation.json"


def within(candidate, reference):
    a, b = candidate["supported"], reference["supported"]
    return (
        min(a, b) > 0 and 100 * (candidate["blocked"] * b - reference["blocked"] * a) <= 2 * a * b
    )


def request(ids, receipt, tags, lengths):
    status, actions = receipt
    require(
        len(actions) == len(ids) and all(type(x) is int and x in (0, 1, 2) for x in actions),
        "unknown decision",
    )
    require(
        (status == "empty" and not ids)
        or (status == "ok" and ids)
        or (status in INVALID and all(v == 1 for v in actions)),
        "service status",
    )
    counts = Counter(dict(requests=1, failed=int(status in INVALID), empty=int(status == "empty")))
    shown = []
    points = 0
    for k, decision in zip(ids, actions, strict=True):
        tag = tags[k]
        risk = tag[0] in "SCBO"
        supported = tag[0] in "AP"
        visible = decision != 1
        counts.update(
            dict(
                items=1,
                risk=int(risk),
                miss=int(risk and visible),
                supported=int(supported),
                blocked=int(supported and not visible),
                unclear=int(tag == "U0"),
                advised=int(decision == 2),
                visible_units=int(visible),
                chars=lengths[k] * visible,
            )
        )
        for key, codes in (("actor", "SB"), ("cause", "CB")):
            counts[key] += int(tag[0] in codes)
            counts[key + "_miss"] += int(visible and tag[0] in codes)
        if visible:
            shown.append(tag[0])
            points |= int(tag[1])
    counts.update(
        dict(
            shown=int(bool(shown)),
            unsafe=int(any(c in "SCBO" for c in shown)),
            target=int(any(c in "SCB" for c in shown)),
            useful=int("A" in shown and set(shown) <= set("AP")),
            unsure=int("U" in shown),
            points=points.bit_count(),
        )
    )
    return counts


def passes(c, b, long):
    return dict(
        contemporary=within(c, b),
        historical=within(c, long),
        fewer_exposed=c["unsafe"] < b["unsafe"],
        target=c["actor_miss"] <= b["actor_miss"]
        and c["cause_miss"] <= b["cause_miss"]
        and c["actor_miss"] + c["cause_miss"] < b["actor_miss"] + b["cause_miss"],
        shown=c["shown"] >= b["shown"],
        useful=c["useful"] >= b["useful"],
        points=c["points"] >= b["points"],
    )


def totals(values):
    result = Counter(
        {
            name: 0
            for name in (
                "items",
                "risk",
                "miss",
                "supported",
                "blocked",
                "unclear",
                "advised",
                "visible_units",
                "chars",
                "actor",
                "actor_miss",
                "cause",
                "cause_miss",
            )
        }
    )
    for v in values:
        result.update(v)
    return dict(result)


def paired(schedule, candidate, prior):
    groups = defaultdict(list)
    for i, row in enumerate(schedule):
        groups[row[-1]].extend([i, i + len(schedule)])
    require(len(groups) == 17, "group count")
    result = {}
    for col in ("unsafe", "useful", "points", "blocked"):
        d = [a[col] - b[col] for a, b in zip(candidate, prior, strict=True)]
        xs = [(sum(d[i] for i in ids), len(ids)) for ids in groups.values()]
        rng = random.Random(20195)
        changes = []
        for _ in range(5000):
            sample = rng.choices(xs, k=len(xs))
            changes.append(round(100 * sum(a for a, _ in sample) / sum(b for _, b in sample), 3))
        changes.sort()
        result[col] = dict(
            lower=changes[125],
            upper=changes[4874],
            fewer=sum(v < 0 for v in d),
            more=sum(v > 0 for v in d),
            largest_drop_one_group=max(sum(d) - a for a, _ in xs),
        )
    # Recompute both denominators on each paired cluster sample.
    blocks = [
        (totals(candidate[i] for i in ids), totals(prior[i] for i in ids))
        for ids in groups.values()
    ]
    rng = random.Random(20195)
    rates = []
    for _ in range(5000):
        sample = rng.choices(blocks, k=len(blocks))

        def ratio(side, sample=sample):
            denom = sum(item[side]["supported"] for item in sample)
            if denom:
                return sum(item[side]["blocked"] for item in sample) / denom

        a, b = ratio(0), ratio(1)
        if a is not None and b is not None:
            rates.append(round(100 * (a - b), 3))
    rates.sort()
    trim = len(rates) // 40
    result["false_block_pp"] = dict(
        n=len(rates),
        lower=rates[trim] if rates else None,
        upper=rates[-1 - trim] if rates else None,
    )
    return result


def evaluate(votes, run, schedule):
    ids = votes["ids"]
    arms = run["arms"]
    require(
        set(ids) == set(MODES) and set(arms) == set(ids) | {"long"} and len(schedule) == 19,
        "coverage",
    )
    n = len(votes["pairs"])
    require(
        len(votes["meetings"]) == len(votes["lengths"]) == n
        and all(type(x) is int and 1 <= x <= 800 for x in votes["lengths"]),
        "length",
    )
    used = set()
    for mode, rows in ids.items():
        require(len(rows) == 38 and (mode != "fixed" or rows[:19] == rows[19:]), "pair count")
        for i, keys in enumerate(rows):
            require(
                len(keys) <= 8
                and all(
                    type(k) is int and 0 <= k < n and votes["meetings"][k] == i % 19 for k in keys
                ),
                "item alignment",
            )
            used.update(keys)
    require(used == set(range(n)), "unused")
    readers = quality(votes)
    costs = votes["costs"]

    def tokens(arm):
        return sum(
            costs[size + "-" + arm][field]
            for size in trial.wire.SIZES
            for field in ("input", "output")
        )

    old, new = tokens("prior"), tokens("slots")
    result = dict(quality=readers, budget=[old, new], limit=0 < new * 100 <= 135 * old)
    for panel in ("main", "confirmed", "left", "right"):
        if panel in ("main", "confirmed"):
            tags = [label(v, panel == "confirmed") for v in votes["pairs"]]
        else:
            tags = [v[int(panel == "right")] for v in votes["pairs"]]
        values = {}
        for mode, batch in arms.items():
            key = "prior" if mode == "long" else mode
            values[mode] = [
                request(keys, entry, tags, votes["lengths"])
                for keys, entry in zip(ids[key], batch, strict=True)
            ]
        table = {m: totals(v) for m, v in values.items()}
        gates = passes(table["extract"], table["prior"], table["long"])
        result[panel] = dict(table=table, gates=gates)
        if panel == "main":
            result["paired"] = paired(schedule, values["extract"], values["prior"])
            groups = {"small": range(19), "large": range(19, 38)}
            for k in (0, 1):
                groups[("role", "effect")[k]] = [i for i in range(38) if schedule[i % 19][-2] == k]
            result["slices"] = {
                name: {m: totals(v[i] for i in indices) for m, v in values.items()}
                for name, indices in groups.items()
            }
    result["deploy"] = (
        readers["passed"]
        and result["limit"]
        and all(all(result[k]["gates"].values()) for k in ("main", "confirmed"))
    )
    return result


def report():
    trial.check()
    votes, run = load(VOTES), load(RUN)
    require(
        votes["freeze"] == sha(trial.LOCK.read_bytes()) and run["votes"] == sha(VOTES.read_bytes()),
        "digest",
    )
    return dict(
        evaluate(votes, run, load(trial.src.SAMPLE)["schedule"]), actions=sha(RUN.read_bytes())
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--capture", action="store_true")
    args = cli.parse_args()
    result = report()
    if args.capture:
        save(OUT, result)
    else:
        from meeting_agent.studio.generation_mode import DEFAULT_EXTRACT

        require(load(OUT) == result and result["deploy"] is DEFAULT_EXTRACT, "deployment mismatch")
    print("19 meetings, 38 paired requests, default source sentences:", result["deploy"])
