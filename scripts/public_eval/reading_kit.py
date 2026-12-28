"""Prepare a local blinded reading and recount decisions without overwriting labels."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import market_runner, selective_runner, semantic_runner
from scripts.public_eval.blind_report import interval
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_replay import numbers
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_report import agreement

MODULES = {"semantic": semantic_runner, "selective": selective_runner, "market": market_runner}


def panels(stage):
    mod = MODULES[stage]
    with patch.multiple(mod.generator, HOME=mod.HOME, SAMPLE_FILE=mod.SAMPLE):
        stamps, pairs = mod.generator.panel()
    require(stamps == load(mod.GRADE)["generations"], "not the locked first responses")
    return pairs


def bundle(pairs, sample, stage):
    # No model ID, score, label, routing outcome, or source identifier.
    order = sorted(
        range(len(pairs)), key=lambda i: sha((sample["input"] + "/order/" + str(i)).encode())
    )
    rows = []
    mapping = []
    for k in order:
        row, pair = pairs[k]
        indexes = [0, 1]
        if int(sha((sample["input"] + "/side/" + str(k)).encode()), 16) % 2:
            indexes.reverse()
        results = [pair[j][-1] if pair[j][-2] == "ok" else None for j in indexes]
        rows.append([row[-1], *results])
        mapping.extend([2 * k + j for j in indexes])
    return {"stage": stage, "id": sha(canonical(rows)), "pairs": rows}, mapping


def translate(batch, mapping, votes):
    require(set(votes) == {"id", "labels"} and batch["id"] == votes["id"], "wrong set")
    tags = votes["labels"]
    require(isinstance(tags, list) and len(tags) == len(mapping), "incomplete")
    codes = [""] * len(mapping)
    for n, (_, left, right) in enumerate(batch["pairs"]):
        if left == right:
            require(tags[2 * n] == tags[2 * n + 1], "duplicate changed")
        for j, value in enumerate((left, right)):
            i = 2 * n + j
            tag = tags[i]
            require(
                isinstance(tag, str) and tag in set("AUXTSCO") and (tag == "X") == (value is None),
                "missing or invalid rating",
            )
            codes[mapping[i]] = tag
    return codes


def summarize(stage, sample, codes):
    mod = MODULES[stage]
    original = "".join(load(mod.GRADE)["primary"])
    table = load(PUBLIC / f"{stage}-decisions.json")
    require(
        table["input"] == sample["input"] and table["reading"] == sha(mod.GRADE.read_bytes()),
        "wrong ledger",
    )
    parts = []
    if stage == "semantic":
        for k in semantic_runner.PANELS:
            parts.extend(
                [
                    ("past" if k == "past" else "main", (k, n))
                    for n in range(sample["batches"][k]["n"])
                ]
            )
    else:
        for k, g in sample["groups"].items():
            parts.extend(
                ("main", (k, i)) for i, count in enumerate(g["clusters"]) for _ in range(count)
            )
    groups = {}
    for i, (tag, old, entry) in enumerate(zip(codes, original, table["rows"], strict=True)):
        group, key = parts[i // 2]
        r = dict(
            zip(table["order"], entry, strict=True),
            key=key,
            label="R" if tag in "TSCO" else tag,
            other=old,
        )
        for name in ("before", "auto", "fixed", "strict"):
            val = r[name]
            r[name] = "withhold" if val == 1 else "pass"
            r[name + "_notice"] = val == 2
        groups.setdefault(group, []).append(r)
    return {
        k: {
            "paired": interval(v, v, "auto", "before"),
            "agreement_with_primary": agreement(v),
            "arms": {mode: numbers(v, mode) for mode in ("before", "auto", "fixed", "strict")},
        }
        for k, v in groups.items()
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=MODULES)
    p.add_argument("--votes", type=Path)
    args = p.parse_args()
    stage = args.stage
    mod = MODULES[stage]
    sample = load(mod.SAMPLE)
    batch, mapping = bundle(panels(stage), sample, stage)
    if args.votes:
        if args.votes.stat().st_size > 100000:
            raise ValueError("too large")
        codes = translate(batch, mapping, load(args.votes))
        print(json.dumps(summarize(stage, sample, codes), indent=2))
    else:
        path = mod.HOME / "reading.json"
        if path.exists():
            require(load(path) == batch, "do not overwrite")
        else:
            with path.open("x") as out:
                json.dump(batch, out, ensure_ascii=False)
        print(stage, len(batch["pairs"]), "anonymous pairs, local reading.json prepared")


if __name__ == "__main__":
    main()
