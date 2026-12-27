"""Paired prompt generations. Only deidentified measures are published."""

import argparse
import json
import os
import time

from scripts.public_eval.blind_model import ASK, MODEL, POLICY, QUESTION, checked4, prompt
from scripts.public_eval.blind_read import decode
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha
from scripts.public_eval.pair_prompt import CONDENSE
from scripts.public_eval.pair_sources import LEDGER, ROSTER

REVIEWS = PUBLIC / "pair-reading.json"
ARMS = ("prior", "concise")


def pairs():
    if sha(ROSTER.read_bytes()) != load(LEDGER)["input"]:
        raise ValueError("wrong corpus")
    if (
        sha((POLICY + QUESTION + ASK).encode())
        != "695c3fa79c350d752772d4dcae6d879b891e8d4e3edfb6574d80835f5ffa5570"
        or sha(CONDENSE.encode())
        != "915e1f6797ea0686de54a0124972a6a7f222a85b35386e1abf240dd0ed849b80"
    ):
        raise ValueError("use the frozen versions of both instructions")
    return load(ROSTER)


def generate(name):
    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("enable local only")
    from mlx_lm import generate as complete
    from mlx_lm.sample_utils import make_sampler

    from meeting_agent.studio.local_planner import checked_model

    small = name == "small"
    selected = [x for x in pairs() if x[2] == name]
    dest = WORK / f"pair-{name}.json"
    if dest.exists():
        raise ValueError("keep first results")
    model, tok = checked_model(MODEL) if small else checked4()
    rows = {}
    for i, (key, _, _, _, _, src) in enumerate(selected):
        if "<|im_" in src:
            raise ValueError("unexpected input")
        record = {}
        for arm in ARMS if i % 2 == 0 else reversed(ARMS):
            text = prompt(tok, src, small, CONDENSE if arm == "concise" else "")
            count = len(tok.encode(text, add_special_tokens=False))
            if count > 1200:
                raise ValueError("token limit")
            tick = time.perf_counter()
            raw = complete(
                model, tok, prompt=text, max_tokens=190, sampler=make_sampler(temp=0), verbose=False
            )
            record[arm] = {
                "reply": raw,
                "in": count,
                "ms": round(1000 * (time.perf_counter() - tick), 2),
                "out": len(tok.encode(raw, add_special_tokens=False)),
            }
        rows[key] = record
        if len(rows) % 8 == 0:
            print(name, len(rows), flush=True)
    dest.write_text(json.dumps(rows, ensure_ascii=False))


def records():
    models = {name: load(WORK / f"pair-{name}.json") for name in ("small", "large")}
    for i, (key, domain, name, _, _, src) in enumerate(pairs(), 1):
        r = models[name][key]
        prompts = list(ARMS)
        if int(sha(("pol-71:" + key).encode()), 16) % 2:
            prompts.reverse()
        yield (
            i,
            key,
            domain,
            name,
            src,
            [(arm, r[arm], *decode(r[arm]["reply"])) for arm in prompts],
        )


def digest_answers():
    return sha(
        json.dumps(
            [[k, *[x[1]["reply"] for x in row]] for _, k, _, _, _, row in records()],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    )


def read(lo, hi):
    for i, _, _, _, src, pair in records():
        if not lo <= i <= hi:
            continue
        text = [v if status == "ok" else "∅" for _, _, status, v in pair]
        if text[1] == text[0]:
            text[1] = "＝左"
        print(json.dumps([i, src, *text], ensure_ascii=False))


def freeze(labels):
    for pair, (_, _, _, _, _, row) in zip(labels, records(), strict=True):
        if len(pair) != 2 or not set(pair) <= set("ARUX"):
            raise ValueError("expected two labels")
        for c, (_, _, s, _) in zip(pair, row, strict=True):
            if s != "ok" and c != "X":
                raise ValueError("missing answer")
        if row[0][3] == row[1][3] and pair[0] != pair[1]:
            raise ValueError("different labels for identical response")
    info = {
        "input": load(LEDGER)["input"],
        "output": digest_answers(),
        "labels": labels,
        "protocol": "One AI source-based reading, identity and prompt order hidden, before accessing either checker.",
    }
    if REVIEWS.exists() and load(REVIEWS) != info:
        raise ValueError("preserve labels")
    REVIEWS.write_text(json.dumps(info, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--generate", choices=("small", "large"))
    p.add_argument("--show", nargs=2, type=int)
    p.add_argument("--labels", nargs="+")
    args = p.parse_args()
    if args.generate:
        generate(args.generate)
    elif args.show:
        read(*args.show)
    elif args.labels:
        freeze(args.labels)
