"""Keep the fourth-round failure and subsequent replay separate from new evidence."""

import argparse
import json
from collections import Counter

from scripts.public_eval.blind_read import labeled
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load
from scripts.public_eval.blind_wire import replay

OUTPUT = PUBLIC / "retest-evaluation.json"
STEPS = ("history", "prior", "scope", "final")
GROUPS = ("committee", "issuer", "small", "large")


def reading(stage, revision):
    dest = WORK / f"{stage}-read-{revision}.json"
    input_by_model = {
        v["key"] + m: v["text"]
        for m in ("small", "large")
        for v in load(WORK / f"{stage}-{m}.json")
    }
    domains = {k: group for k, group, *_ in load(WORK / f"{stage}.json")}
    rows = []
    for _, side, key, src, name, status, text, label in labeled(stage):
        issue, caution = replay(src, input_by_model[key + name], compact=revision != "history")
        rows.append(
            dict(
                key=key,
                side=side,
                domain=domains[key],
                model=name,
                status=status,
                label=label,
                exact=bool(text) and norm(src) == norm(text),
                short=bool(norm(text)) and len(norm(text)) * 10 <= 9 * len(norm(src)),
                rules=issue,
                caution=caution,
            )
        )
    if dest.exists() and load(dest) != rows:
        raise ValueError("do not overwrite an earlier result")
    dest.write_text(json.dumps(rows))
    print(stage, revision, Counter((v["label"], v["rules"] != "pass") for v in rows))


def values(stage, name):
    return load(WORK / f"{stage}-read-{name}.json")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--replay", choices=STEPS)
    p.add_argument("--stage", choices=["support", "retest"])
    args = p.parse_args()
    if args.replay:
        reading(args.stage, args.replay)
