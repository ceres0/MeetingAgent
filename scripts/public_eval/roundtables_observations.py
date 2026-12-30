"""Log only anonymous observations from the previous release and its rejected challenger.

A faithful service replay determines eligibility. The original label, prior
action, and corpus and group codes do not enter either scoring function.
"""

import argparse
import json
from collections import Counter
from math import isfinite
from unittest.mock import patch

from meeting_agent.studio import (
    clause_policy,
    context_route,
    probe_policy,
    slot_router,
    topic_router,
)
from scripts.public_eval import dialogues_regression, dialogues_service, roundtables_history
from scripts.public_eval.clause_service import one
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.round_features import encode
from scripts.public_eval.roundtables_regression import HISTORY
from scripts.public_eval.turns_features import decode

DATA = PUBLIC / "roundtables-training.json"


def reference():
    prior = dialogues_regression.expand()[1]
    return {
        k: prior[arm] + load(dialogues_service.target(tag))["results"][mode]["actions"]
        for k, arm, tag, mode in (
            ("shown", "off", "delivery", "delivery"),
            ("prior", "grounded", "candidate", "grounded"),
        )
    }


def measure(local, refs, text, kind, assessment, rank, gap):
    value = rank(local, refs, text, assessment, -1e6)
    if value is None:
        return None
    base = context_route.cut("targeted", kind, text, refs, assessment.values)
    _, cut, _ = probe_policy.choose(
        local, refs, text, assessment, kind, base, lambda *_: value, gap
    )
    reading = slot_router.inspect(local, refs, text, kind, value, base, cut)
    topic = reading.topic
    view = reading.view
    return [
        kind,
        value,
        base,
        cut,
        topic.focus if topic else "no",
        reading.signal,
        view.channel if view else "none",
    ], reading.values


def record(request, before):
    found = {}
    original = topic_router.review

    def tap(local, refs, text, existing, **args):
        key = text, tuple(sorted(refs))
        info = measure(
            local, refs, text, args["kind"], args["assessment"], args["rank"], args["gap"]
        )
        require(found.setdefault(key, info) == info, "different features for repeated statement")
        return original(local, refs, text, existing, **args)

    with (
        patch.object(topic_router, "review", tap),
        patch.multiple(clause_policy, GUARD="grounded", RECOVER=True),
    ):
        output = one(request.row, len(request.labels), "daily")
    require(output == before, "research replay changed")
    return found


def extract():
    requests = roundtables_history.study()
    require(sha(canonical([r.description() for r in requests])) == HISTORY, "wrong cohort")
    older = reference()
    rows = []
    skipped = Counter()
    for i, r in enumerate(requests):
        status, prior = older["shown"][i]
        require(prior == r.previous, "wrong release")
        if not r.labels:
            continue
        tests = older["prior"][i]
        found = record(r, tests)
        for j, (statement, labels) in enumerate(
            zip(json.loads(r.row["raw"])["items"], r.labels, strict=True)
        ):
            g, d, _, other = labels
            key = statement["text"], tuple(sorted(statement["refs"]))
            if g == "U" or prior[j] == 1 or not found.get(key):
                skipped["uncertain" if g == "U" else "held" if prior[j] == 1 else "not_routed"] += 1
                continue
            require(status == "ok", "invalid earlier response")
            details, f = found[key]
            rows.append(
                [[i, j], r.panel, int(r.key), g, d, other, prior[j], tests[1][j], details, f]
            )
        if i % 500 == 0:
            print(i, len(rows), flush=True)
    return dict(input=HISTORY, rows=rows, skipped=skipped, total=4621)


def restore():
    from scripts.public_eval.roundtables_regression import earlier

    data = decode(load(DATA))
    history, _ = earlier()
    previous = reference()
    require(
        data["input"] == HISTORY
        and data["total"] == 4621
        and len(data["rows"]) == 2517
        and sum(data["skipped"].values()) + len(data["rows"]) == data["total"],
        "different measurements",
    )
    last = (-1, -1)
    for row in data["rows"]:
        (i, j), panel, group, g, detail, other, shown, test, context, f = row
        require(
            type(i) is int
            and type(j) is int
            and last < (i, j)
            and 0 <= i < len(history)
            and 0 <= j < len(history[i]["observed"]),
            "bad slot",
        )
        h = history[i]
        grade, tag, _, reader = h["observed"][j]
        kind, raw, base, cut, focus, signal, channel = context
        require(
            panel == h["panel"]
            and type(group) is int
            and str(group) == h["group"]
            and g == grade
            and g != "U"
            and detail == tag
            and other == reader
            and shown == previous["shown"][i][1][j] != 1
            and test == previous["prior"][i][1][j]
            and type(raw) is float
            and isfinite(raw)
            and abs(raw) < 100
            and base in (1.0, 1.25, 1.75, 2.5)
            and round(base - cut, 4) in (0.0, 0.35, 0.5)
            and (
                signal is None
                and focus == "no"
                or type(signal) is float
                and isfinite(signal)
                and abs(signal) < 100
            )
            and ("kind_" + kind) in f
            and ("focus_" + focus) in f
            and ("view_" + channel) in f
            and all(type(z) is float and 0 <= z <= 1 for z in f.values()),
            "invalid feature or label",
        )
        last = i, j
    return data["rows"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        content = encode(extract())
        if not DATA.exists():
            with DATA.open("xb") as output:
                output.write(content)
        require(DATA.read_bytes() == content, "different observations")
    print(len(restore()), "routed statements")
