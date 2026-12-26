"""Replay the unchanged product scoring path. Public snapshots contain aggregates only."""

import argparse
import json
import random
import re

from scripts.public_eval.briefing import read, supplement
from scripts.public_eval.coverage import assess
from scripts.public_eval.environment import meetings as environment
from scripts.public_eval.field_archive import OUT
from scripts.public_eval.hk import additional
from scripts.public_eval.hk import read as hk
from scripts.public_eval.media import read as media
from scripts.public_eval.press import meetings
from scripts.public_eval.press_history import read as earlier_press
from scripts.public_eval.score import fingerprint
from scripts.public_eval.sources import digest, records
from scripts.public_eval.summarize import DRAWS, SEED, load, write

SOURCES = [
    "media-dev",
    "media-test",
    "extra-test",
    "hk2-test",
    "history-test",
    "hk-dev",
    "hk-test",
    "earlier-test",
    "recovered-test",
    "briefing-dev",
    "briefing-test",
    "briefing-later",
    "stats-train",
    "stats-dev",
    "stats-test",
    "environment",
    "mot-dev",
    "mot-test",
    "vcsum-dev",
    "vcsum-test",
]
BASELINE = "05a7064605cfb1dd6452a78e190e0c35d8171371b04d796361adb21a64af06a3"


def corpus(source):
    name, _, split = source.partition("-")
    if name in {"earlier", "recovered"}:
        return supplement("earlier" if name == "earlier" else "briefing")
    if name in {"extra", "hk2"}:
        return additional(name == "hk2")
    if name == "media":
        return media(split)
    if name == "history":
        return earlier_press()
    if name == "hk":
        return hk(split)
    if name == "briefing":
        return read(split)
    if name == "stats":
        return list(meetings(split, with_questions=False)), []
    if name == "environment":
        return list(environment()), []
    return list(records(name, split)), []


def paired(left, right, numerator, denominator):
    if set(left) != set(right):
        raise ValueError("different meeting list")
    if any(x.get(denominator, 0) != right[k].get(denominator, 0) for k, x in left.items()):
        raise ValueError("denominator changed")
    rows = [
        (right[k].get(numerator, 0) - x.get(numerator, 0), x[denominator])
        for k, x in sorted(left.items())
        if x.get(denominator, 0)
    ]
    if not rows:
        return None

    def mean(sample):
        return round(sum(x for x, _ in sample) / sum(n for _, n in sample), 6)

    rand = random.Random(SEED)
    values = sorted(mean(rand.choices(rows, k=len(rows))) for _ in range(DRAWS))
    return {
        "groups": len(rows),
        "delta": mean(rows),
        "percentile_95": [values[DRAWS // 40], values[DRAWS - DRAWS // 40 - 1]],
    }


def trial(source):
    ds, skip = corpus(source)
    signature = digest(
        json.dumps([[d.uid, d.text_hash, [[q.question, q.spans] for q in d.queries]] for d in ds])
    )
    result = {"source": source, "signature": signature, "skipped": skip, "code": fingerprint()}
    for variant in ["standard", "cautious"]:
        result[variant] = assess(ds, variant)
    if result["standard"]["selection"] != result["cautious"]["selection"]:
        raise ValueError("controls changed")
    return result


def report(old, new, names, expected=BASELINE):
    out = {"baseline": expected, "draws": DRAWS, "seed": SEED, "results": {}}
    for name in names:
        before = load(OUT / old / f"{name}.json")
        after = load(OUT / new / f"{name}.json")
        if (
            before["code"] != expected
            or out.setdefault("candidate", after["code"]) != after["code"]
        ):
            raise ValueError("version mismatch")
        row = out["results"][name] = {}
        for field in ("source", "signature", "skipped"):
            if before[field] != after[field] or (field == "source" and before[field] != name):
                raise ValueError("source mismatch")
            row[field] = before[field]
        for variant in ["standard", "cautious"]:
            a, b = before[variant], after[variant]
            if (
                a["selection"] != b["selection"]
                or a["code"] != before["code"]
                or b["code"] != after["code"]
            ):
                raise ValueError("non-paired results")
            diff = {
                k: paired(
                    a["by_meeting"], b["by_meeting"], k, "n" if k != "abstained" else "controls"
                )
                for k in ("first", "five", "abstained")
            }
            row[variant] = {
                "selection": a["selection"],
                "before": a["metrics"],
                "after": b["metrics"],
                "differences": diff,
            }
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen")
    p.add_argument("--compare")
    p.add_argument("--against-code", default=BASELINE)
    p.add_argument("--sets", nargs="+", choices=SOURCES, default=["briefing-dev"])
    opts = p.parse_args()
    if not all(re.fullmatch("[a-zA-Z0-9_-]{1,64}", v) for v in [opts.run, opts.compare or "old"]):
        p.error("unsafe run name")
    directory = OUT / opts.run
    if opts.compare:
        write(directory / "qa.json", report(opts.compare, opts.run, opts.sets, opts.against_code))
    else:
        code = fingerprint()
        if opts.frozen != code and any(s.endswith(("test", "later")) for s in opts.sets):
            p.error("freeze the code before testing")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for s in opts.sets:
            data = trial(s)
            if data["code"] != code:
                raise ValueError("source code changed during scoring")
            print(
                s,
                [
                    [
                        data[v]["metrics"].get(k, 0)
                        for k in ("n", "first", "five", "controls", "abstained")
                    ]
                    for v in ("standard", "cautious")
                ],
                len(data["skipped"]),
                flush=True,
            )
            write(directory / f"{s}.json", data)
