"""Disclose the impact by meeting type, without replacing the registered decision."""

import argparse
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from scripts.public_eval import (
    briefings_boundaries as boundaries,
)
from scripts.public_eval import (
    briefings_gate as gate,
)
from scripts.public_eval import (
    briefings_inputs as sources,
)
from scripts.public_eval import (
    briefings_ledger as ledger,
)
from scripts.public_eval import (
    briefings_report as report,
)
from scripts.public_eval import (
    briefings_wire as wire,
)
from scripts.public_eval.clause_report import request_metrics
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "briefings-slices.json"


def partitions():
    s = load(sources.SAMPLE)
    all_ = set(range(s["n"]))
    questions = load(sources.REVIEW)["reviews"]
    keys = sources.pages.urls()
    held = boundaries.verify()

    def subset(fn):
        return {
            i
            for i, (meta, entry, schedule) in enumerate(
                zip(s["metadata"], s["checks"], s["schedule"], strict=True)
            )
            if fn(meta, entry, schedule, questions[str(meta[0])])
        }

    forum = all_
    callbacks = subset(lambda m, e, p, r: bool(r[2]))
    repeated = subset(lambda m, e, p, r: e[5])
    multi = subset(lambda m, e, p, r: r[3] >= 2)
    named = subset(lambda m, e, p, r: e[1] + int("q" in e[0]) >= 3)
    plain = subset(lambda m, e, p, r: p[3])
    long = subset(lambda m, e, p, r: p[1] >= 6)
    fresh = all_ - held
    require(
        len(all_) == 52
        and len(repeated) == 52
        and len(plain) == 13
        and len(callbacks) == 52
        and len(subset(lambda m, e, p, r: e[3])) == 10
        and len(forum & named) == 19
        and len(multi) == 15
        and len(held) == 22,
        "distribution drift",
    )
    subjects = defaultdict(set)
    for i, v in enumerate(s["metadata"]):
        subjects[urlsplit(keys[v[0]]).hostname].add(i)
    return dict(
        discussions=forum,
        responds=callbacks,
        four_or_more=subset(lambda m, e, p, r: e[1] + int("q" in e[0]) >= 4),
        at_least_three=forum & named,
        two=forum - named,
        return_named=repeated,
        multiple_officials=multi,
        one_group_joint=multi & subset(lambda m, e, p, r: len(r[0]) == 1),
        across_groups=multi & subset(lambda m, e, p, r: len(r[0]) > 1),
        one_company_voice=all_ - multi,
        recent=subset(lambda m, e, p, r: m[1] >= "2024-01-01"),
        new_speakers=fresh,
        seen_name=held,
        new_staff=multi & fresh,
        no_numbers=plain,
        numbers=all_ - plain,
        sparse=subset(lambda m, e, p, r: not e[3]),
        dense=subset(lambda m, e, p, r: e[3]),
        eight_turns=subset(lambda m, e, p, r: p[1] == 8),
        long=long,
        short=all_ - long,
        **subjects,
    )


def matched():
    form = load(wire.GRADE)["controls"]
    other = load(wire.SECOND)["codes"][len(load(wire.GRADE)["entries"]) :]
    require(len(form) == len(other) == 6 * wire.PAIRS, "lost markers")
    agreement = Counter()
    for i in range(0, len(form), 2):
        a, b = form[i : i + 2]
        require(a[0] == b[0] and a[1] == 0 and b[1] == 1, "broken contrast pair")
        x = a[2][0] in ("A", "P") and b[2][0] in ("T", "C", "S", "O")
        y = tuple(code[1] for code in other[i : i + 2]) == ("A", "R")
        for label, flag in [("primary", x), ("secondary", y), ("both", x and y)]:
            agreement[a[0] + "_" + label] += int(flag)
    return agreement


def summarize():
    replies = ledger.load_results()[0]
    results = {}
    for name, keys in partitions().items():
        group = [r for r in replies if r["record"]["key"] in keys]
        rows = [v for q in group for v in q["statements"]]
        require(len(group) == len(keys) * 2, "missing request")
        results[name] = dict(
            windows=len(keys),
            clusters=len({q["record"]["cluster"] for q in group}),
            scores={m: stats(rows, m) for m in gate.METHODS},
            requests={m: request_metrics(group, m) for m in gate.METHODS},
        )
    return dict(
        source=sha(report.SOURCE.read_bytes()),
        study=sha(report.OUT.read_bytes()),
        matched=matched(),
        groups=results,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = summarize()
    if args.write:
        save(OUT, data)
    require(data == load(OUT), "changed subsets")
    print(len(data["groups"]), "overlapping groups", data["matched"])
