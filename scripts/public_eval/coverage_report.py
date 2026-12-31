"""Recompute decisions, paired arm comparisons and stability from anonymous numbers."""

import argparse
import random
from collections import Counter, defaultdict

from scripts.public_eval import coverage_ballots as ballots
from scripts.public_eval import coverage_sources as source
from scripts.public_eval import panelists_report as prior
from scripts.public_eval.coverage_service import MODES
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

RUN = PUBLIC / "coverage-actions.json"
OUT = PUBLIC / "coverage-evaluation.json"
OPTIONS = ("auto", "fixed")


def measure(ids, receipt, tags, ledger, facts, cap=None):
    # Reuse old service and error accounting. New labels are sets, not bit masks.
    labels = {k: tags[k][0] + "0" for k in ids}
    length = {k: ledger[k][2] for k in ids}
    counts = prior.request(ids, receipt, labels, length)
    shown = set()
    exact = set()
    credits = set()
    used = 0
    for uid, action in zip(ids, receipt[1], strict=True):
        if action == 1:
            continue
        _, turn, n, matched = ledger[uid]
        if cap is not None and used + n > cap:
            continue
        used += n
        shown.add(turn)
        if tags[uid][0] in "AP":
            exact.update(matched)
        if tags[uid][0] == "A":
            credits.update(tags[uid][1:].replace("0", ""))
    counts["points"] = len(credits)
    counts["length_capped_chars"] = used
    counts["a"] = len(credits & set("12"))
    counts["b"] = len(credits & set("34"))
    counts["exact"] = len(exact)
    counts["opportunities"] = len(facts)
    counts["reached"] = sum(n in shown for n, _ in facts)
    for j, (turn, _) in enumerate(facts, 1):
        credited = str(j) in credits
        counts["alternative"] += int(credited and turn not in shown)
        counts["wrong_turn"] += int(not credited and turn not in shown)
        counts["incomplete"] += int(not credited and turn in shown)
    require(
        len(facts) == counts["points"] + counts["wrong_turn"] + counts["incomplete"], "lost points"
    )
    return counts


def gates(candidate, base):
    return dict(
        false_blocks=prior.within(candidate, base),
        risks=all(candidate[k] <= base[k] for k in ("unsafe", "actor_miss", "cause_miss")),
        access=all(candidate[k] >= base[k] for k in ("shown", "useful")),
        coverage=candidate["points"] > base["points"]
        and all(candidate[k] >= base[k] for k in ("a", "b", "exact")),
        tokens=candidate["tokens"] * 100 <= base["tokens"] * 110,
    )


def choose(panels, passed):
    valid = [
        m
        for m in OPTIONS
        if passed and all(all(panels[k]["gates"][m].values()) for k in ("main", "confirmed"))
    ]
    return max(
        valid, key=lambda m: (panels["main"]["table"][m]["points"], m == "fixed"), default="legacy"
    )


def paired(groups, arm, original):
    # Resample the linked group, keeping both model positions in each draw.
    values = []
    for indices in groups.values():
        a = prior.totals(arm[i] for i in indices)
        b = prior.totals(original[i] for i in indices)
        values.append(
            (
                a["points"] - b["points"],
                a["opportunities"],
                a["blocked"],
                a["supported"],
                b["blocked"],
                b["supported"],
            )
        )
    rng = random.Random(19621)
    coverage = []
    blocks = []
    for _ in range(5000):
        points, n, fp, a, old, b = map(sum, zip(*rng.choices(values, k=len(values)), strict=True))
        coverage.append(round(100 * points / n, 3))
        if a and b:
            blocks.append(round(100 * (fp / a - old / b), 3))

    def interval(data):
        data.sort()
        cut = len(data) // 40
        return [len(data), data[cut], data[-1 - cut]] if data else [0, None, None]

    gain = sum(x[0] for x in values)
    return dict(
        coverage=interval(coverage),
        blocks=interval(blocks),
        min_gain_drop_one_group=min(gain - x[0] for x in values),
        gained=sum(x["points"] > y["points"] for x, y in zip(arm, original, strict=True)),
        lost=sum(x["points"] < y["points"] for x, y in zip(arm, original, strict=True)),
    )


def validate(votes, run, schedule):
    entries = votes["items"]
    n = len(entries)
    require(
        n == len(votes["pairs"])
        and n > 0
        and len(schedule) == 32
        and set(votes["ids"]) == set(MODES) == set(run["actions"]),
        "study size",
    )
    require(
        all(
            0 <= i < len(schedule)
            and 0 < ref <= len(schedule[i]["seats"])
            and 0 < chars <= 800
            and mask == "".join(sorted(set(mask)))
            and set(mask) <= set("1234")
            for i, ref, chars, mask in entries
        ),
        "item ledger",
    )
    require(
        len(votes["local"]) == 64
        and all(type(x) is bool for x in votes["local"])
        and votes["local"][:32] == votes["local"][32:],
        "not a pre-inference choice",
    )
    used = set()
    for m, rows in votes["ids"].items():
        require(
            len(rows) == len(run["actions"][m]) == 64 and (m != "fixed" or rows[:32] == rows[32:]),
            "incomplete arm",
        )
        for j, ids in enumerate(rows):
            require(
                len(ids) <= (2 if m == "legacy" else 3)
                and all(type(k) is int and 0 <= k < n and entries[k][0] == j % 32 for k in ids),
                "misaligned response",
            )
            used.update(ids)
            if m != "legacy":
                require(
                    sum(entries[k][2] for k in ids) <= 320
                    and all(entries[k][2] <= 212 for k in ids),
                    "excerpt budget exceeded",
                )
    require(used == set(range(n)), "unlinked claim")
    for arm in ("legacy", "index"):
        costs = run["tokens"][arm]
        require(
            len(costs) == 64
            and all(len(v) == 2 and 0 < v[0] <= 1800 and 0 <= v[1] <= 420 for v in costs),
            "cost",
        )
        for i, size in enumerate(ballots.wire.SIZES):
            total = votes["costs"][size + "-" + arm]
            require(
                [sum(v[j] for v in costs[i * 32 : (i + 1) * 32]) for j in (0, 1)]
                == [total["input"], total["output"]],
                "token drift",
            )


def evaluate(votes, run, schedule, facts):
    validate(votes, run, schedule)
    for anchors, episode in zip(facts, schedule, strict=True):
        require(
            len(anchors) == 4
            and all(
                1 <= n <= len(episode["seats"])
                and 1 <= len(widths) <= 3
                and all(2 <= q <= 26 for q in widths)
                for n, widths in anchors
            ),
            "reference positions",
        )
    result = dict(quality=ballots.quality(votes))
    groups = defaultdict(list)
    for i, s in enumerate(schedule):
        groups[s["group"]].extend((i, i + 32))
    require(len(groups) == 18 and len(facts) == 32, "cluster or question drift")
    biggest = set(max(groups.values(), key=len))
    for panel in ("main", "confirmed", "first", "second"):
        tags = [
            ballots.resolve(v, panel == "confirmed")
            if panel in ("main", "confirmed")
            else v[int(panel == "second")]
            for v in votes["pairs"]
        ]
        data = defaultdict(list)
        capped = Counter()
        for j in range(64):
            limit = None
            for mode in MODES:
                row = (
                    votes["ids"][mode][j],
                    run["actions"][mode][j],
                    tags,
                    votes["items"],
                    facts[j % 32],
                )
                counts = measure(*row)
                if mode == "legacy":
                    limit = counts["chars"]
                counts["calls"] = int(mode != "fixed")
                counts["tokens"] = (
                    sum(run["tokens"]["legacy" if mode == "legacy" else "index"][j])
                    if mode != "fixed"
                    else 0
                )
                data[mode].append(counts)
                if panel == "main":
                    short = measure(*row, cap=limit)
                    capped[mode] += short["points"]
                    if mode == ("fixed" if votes["local"][j] else "context"):
                        capped["auto"] += short["points"]
            data["auto"].append(data["fixed" if votes["local"][j] else "context"][j])
        table = {m: prior.totals(values) for m, values in data.items()}
        result[panel] = dict(
            table=table, gates={m: gates(table[m], table["legacy"]) for m in OPTIONS}
        )
        if panel == "main":
            result["capped"] = dict(capped)
            result["paired"] = {m: paired(groups, data[m], data["legacy"]) for m in OPTIONS}
            result["versus_fixed"] = paired(groups, data["auto"], data["fixed"])
            slices = dict(
                small=range(32),
                large=range(32, 64),
                other_groups=[j for j in range(64) if j not in biggest],
                roles=range(0, 64, 2),
                effects=range(1, 64, 2),
            )
            result["slices"] = {
                name: {m: prior.totals(v[i] for i in selected) for m, v in data.items()}
                for name, selected in slices.items()
            }
    result["choice"] = choose(result, result["quality"]["passed"])
    return result


def summarize():
    ballots.wire.check()
    votes, run = load(ballots.VOTES), load(RUN)
    require(
        votes["freeze"] == sha(ballots.wire.LOCK.read_bytes())
        and run["ballots"] == sha(ballots.VOTES.read_bytes()),
        "drift",
    )
    fields = evaluate(votes, run, source.check()["entries"], load(ballots.FACTS)["anchors"])
    return dict(fields, run=sha(RUN.read_bytes()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--capture", action="store_true")
    args = cli.parse_args()
    result = summarize()
    if args.capture:
        save(OUT, result)
    else:
        from meeting_agent.studio.generation_mode import SELECTION

        require(load(OUT) == result and result["choice"] == SELECTION, "shipping mismatch")
        selected = load(PUBLIC / "coverage-delivery.json")
        routes = load(ballots.VOTES)["local"]
        require(
            selected["out"] == sha(OUT.read_bytes())
            and selected["routes"]
            == [
                ("fixed" if local else "context") if SELECTION == "auto" else SELECTION
                for local in routes
            ],
            "release not replayed",
        )
    print("32 meetings, 64 comparisons, 256 reference positions", result["choice"])
