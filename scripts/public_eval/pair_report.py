"""Isolate generation versus verification. All responses are replayed unchanged."""

import argparse
import json
import random
import statistics
from collections import Counter

from scripts.public_eval.blind_sample import norm
from scripts.public_eval.blind_sources import load
from scripts.public_eval.blind_wire import replay
from scripts.public_eval.pair_generate import (
    ARMS,
    BATCHES,
    digest_answers,
    records,
    verify_original,
)

CHECKERS = ("baseline", "release")


def outcomes(batch, checker):
    review = load(batch.reviews)
    if review["input"] != load(batch.ledger)["input"] or review["output"] != digest_answers(batch):
        raise ValueError("different model run or selected text")
    data = []
    for labels, (i, k, source, model, raw, pair) in zip(
        review["labels"], records(batch), strict=True
    ):
        trial = {"key": k, "sample": i, "source": source, "model": model}
        for label, (arm, packet, status, claim) in zip(labels, pair, strict=True):
            # The legacy server never generated with the new prompt. Its
            # crossover is deliberately a response-only replay.
            actual, _ = replay(
                raw, packet["reply"], compact=checker == "release" and arm == "concise"
            )
            if status != "ok" and label != "X":
                raise ValueError("answer missing")
            valid = label != "X"
            same = valid and norm(claim) == norm(raw)
            short = valid and len(norm(claim)) * 10 <= 9 * len(norm(raw))
            passed = actual == "pass" and valid
            trial[arm] = {
                "label": label,
                "code": actual,
                "pass": passed,
                "copy": same,
                "short": short,
                "goal": passed and label == "A" and short,
                "leaked": passed and label == "R",
                "false_stop": not passed and label == "A",
                "tokens": packet["out"],
                "prefill": packet["in"],
                "ms": packet["ms"],
            }
        data.append(trial)
    dest = batch.decisions(checker)
    if dest.exists() and load(dest) != data:
        raise ValueError("keep first checker results")
    dest.write_text(json.dumps(data))


def stats(values):
    c = Counter()
    for v in values:
        c[v["label"]] += 1
        c.update(
            total=1,
            copy=v["copy"],
            short=v["short"],
            accepted=v["pass"],
            usable=v["goal"],
            leaked=v["leaked"],
            false_stop=v["false_stop"],
            tokens=v["tokens"],
            prefill=v["prefill"],
            noncopy_supported=v["label"] == "A" and not v["copy"],
            noncopy_stopped=v["false_stop"] and not v["copy"],
        )
    c["errors"] = c["leaked"] + c["false_stop"]
    c["loss3"] = c["errors"] + 2 * c["leaked"]
    c["loss5"] = c["errors"] + 4 * c["leaked"]
    c["median_ms"] = round(statistics.median(v["ms"] for v in values), 2)
    return dict(c)


def delta(pairs, metric):
    n = len(pairs)
    changes = [int(b[metric]) - int(a[metric]) for a, b in pairs]
    rng = random.Random(422610)
    draws = sorted(100 * sum(rng.choices(changes, k=n)) / n for _ in range(4000))
    return {
        "n": n,
        "up": changes.count(1),
        "down": changes.count(-1),
        "difference": sum(changes),
        "interval_pp": [round(draws[100], 2), round(draws[3900], 2)],
    }


def build(batch):
    loaded = {k: load(batch.decisions(k)) for k in CHECKERS}
    for a, b in zip(*loaded.values(), strict=True):
        if [a[k] for k in ("model", "key", "sample", "source")] != [
            b[k] for k in ("model", "key", "sample", "source")
        ]:
            raise ValueError("unmatched samples")
        for arm in ARMS:
            if a[arm]["label"] != b[arm]["label"]:
                raise ValueError("judgment drift")
    conditions = {
        f"{arm}_{checker}": [row[arm] for row in loaded[checker]]
        for arm in ARMS
        for checker in CHECKERS
    }
    result = {}
    for group in ["all", "small", "large", *batch.groups]:
        result[group] = {
            k: stats(
                [
                    v
                    for v, doc in zip(rows, loaded["baseline"], strict=True)
                    if group in {"all", doc["model"], doc["source"]}
                ]
            )
            for k, rows in conditions.items()
        }
    result["paired"] = []
    for left, right in [
        ("prior_baseline", "prior_release"),
        ("concise_baseline", "concise_release"),
        ("prior_baseline", "concise_baseline"),
        ("prior_release", "concise_release"),
        ("prior_baseline", "concise_release"),
    ]:
        values = list(zip(conditions[left], conditions[right], strict=True))
        result["paired"].append(
            {
                "from": left,
                "to": right,
                **{k: delta(values, k) for k in ("goal", "leaked", "false_stop")},
            }
        )
    return result


def verify(batch, report):
    source = load(batch.ledger)
    labels = load(batch.reviews)
    if batch.name == "council":
        verify_original(labels["labels"])
    n = source["n"]
    assert len(labels["labels"]) == n and n <= 64
    counts = source["counts"]
    sizes = {
        "all": n,
        "small": counts.get("small", 32),
        "large": counts.get("large", 32),
        **{g: counts.get(g, counts.get(g + "_included")) for g in batch.groups},
    }
    assert sizes["small"] + sizes["large"] == sum(sizes[g] for g in batch.groups) == n
    assert labels["input"] == source["input"]
    for scope in ("all", "small", "large", *batch.groups):
        for k, s in report[scope].items():
            assert s["total"] == sizes[scope] == sum(s.get(g, 0) for g in "ARUX")
            assert s["leaked"] <= s.get("R", 0) and s["false_stop"] <= s.get("A", 0)
            assert s["errors"] == s["leaked"] + s["false_stop"]
            assert s["usable"] <= min(
                s["short"], s["accepted"], s["noncopy_supported"] - s["noncopy_stopped"]
            )
            for name in ("A", "R", "U", "X", "copy", "short", "tokens", "prefill"):
                assert s.get(name, 0) == report[scope][k.split("_")[0] + "_baseline"].get(name, 0)
            if scope == "all":
                for name in s:
                    if name != "median_ms":
                        assert s[name] == report["small"][k].get(name, 0) + report["large"][k].get(
                            name, 0
                        )
                        assert s[name] == report[batch.groups[0]][k].get(name, 0) + report[
                            batch.groups[1]
                        ][k].get(name, 0)
    for p in report["paired"]:
        a, b = report["all"][p["from"]], report["all"][p["to"]]
        for metric, name in [
            ("goal", "usable"),
            ("leaked", "leaked"),
            ("false_stop", "false_stop"),
        ]:
            v = p[metric]
            assert v["up"] - v["down"] == v["difference"] == b[name] - a[name]
            assert v["up"] + v["down"] <= v["n"] == n


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--batch", choices=BATCHES, default="pair")
    p.add_argument("--replay", choices=CHECKERS)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    batch = BATCHES[args.batch]
    if args.replay:
        outcomes(batch, args.replay)
    else:
        data = build(batch) if args.write else load(batch.evaluation)
        verify(batch, data)
        if args.write:
            batch.evaluation.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        print("Verified paired prompt and verifier exposures.")
