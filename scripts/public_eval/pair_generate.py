"""Paired prompt generations. Only deidentified measures are published."""

import argparse
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from scripts.public_eval import council_layout, council_sample, pair_sources
from scripts.public_eval.blind_model import ASK, MODEL, POLICY, QUESTION, checked4, prompt
from scripts.public_eval.blind_read import decode
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha
from scripts.public_eval.pair_prompt import CONDENSE


@dataclass(frozen=True)
class Batch:
    name: str
    ledger: Path
    roster: Path
    groups: tuple[str, str]

    @property
    def reviews(self):
        return PUBLIC / f"{self.name}-reading.json"

    def responses(self, model):
        prefix = {"initial": "council", "council": "council-traced"}.get(self.name, self.name)
        return WORK / f"{prefix}-{model}.json"

    def decisions(self, checker):
        prefix = "" if self.name == "pair" else self.name + "-"
        return WORK / f"{prefix}cross-{checker}.json"

    @property
    def evaluation(self):
        return PUBLIC / f"{self.name}-evaluation.json"


INITIAL = Batch("initial", council_sample.LEDGER, council_sample.ROSTER, ("year24", "year25"))
BATCHES = {
    "pair": Batch("pair", pair_sources.LEDGER, pair_sources.ROSTER, ("committee", "issuers")),
    "council": Batch("council", council_layout.LEDGER, council_layout.ROSTER, ("year24", "year25")),
}
ARMS = ("prior", "concise")


def pairs(batch):
    if sha(batch.roster.read_bytes()) != load(batch.ledger)["input"]:
        raise ValueError("wrong corpus")
    if (
        sha((POLICY + QUESTION + ASK).encode())
        != "695c3fa79c350d752772d4dcae6d879b891e8d4e3edfb6574d80835f5ffa5570"
        or sha(CONDENSE.encode())
        != "915e1f6797ea0686de54a0124972a6a7f222a85b35386e1abf240dd0ed849b80"
    ):
        raise ValueError("use the frozen versions of both instructions")
    rows = load(batch.roster)
    if batch.name == "council":
        layout = load(batch.ledger)
        for i, (earlier, now) in enumerate(zip(pairs(INITIAL), rows, strict=True), 1):
            if earlier[1:4] != now[1:4] or earlier[4][0] != now[4][0]:
                raise ValueError("document, page or generator changed")
            if (earlier != now) != (i in layout["repaired_positions"]):
                raise ValueError("only repair a failed source")
    return rows


def generate(batch, name):
    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("enable local only")
    from mlx_lm import generate as complete
    from mlx_lm.sample_utils import make_sampler

    from meeting_agent.studio.local_planner import checked_model

    small = name == "small"
    selected = [x for x in pairs(batch) if x[2] == name]
    dest = batch.responses(name)
    if dest.exists():
        raise ValueError("keep first results")
    frozen = {}
    if batch.name == "council":
        if digest_answers(INITIAL) != load(batch.ledger)["initial_generations"]:
            raise ValueError("different first generations")
        frozen = load(INITIAL.responses(name))
    model, tok = checked_model(MODEL) if small else checked4()
    rows = {}
    for i, (key, _, _, _, _, src) in enumerate(selected):
        if key in frozen:
            rows[key] = frozen[key]
            continue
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


def records(batch):
    models = {name: load(batch.responses(name)) for name in ("small", "large")}
    if batch.name == "council":
        if digest_answers(INITIAL) != load(batch.ledger)["initial_generations"]:
            raise ValueError("different first responses")
        for model, values in models.items():
            first = load(INITIAL.responses(model))
            if any(values[k] != first[k] for k in values.keys() & first.keys()):
                raise ValueError("do not regenerate an initially valid response")
    for i, (key, domain, name, _, _, src) in enumerate(pairs(batch), 1):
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


def digest_answers(batch):
    return sha(
        json.dumps(
            [[k, *[x[1]["reply"] for x in row]] for _, k, _, _, _, row in records(batch)],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    )


def read(batch, lo, hi):
    for i, _, _, _, src, pair in records(batch):
        if not lo <= i <= hi:
            continue
        text = [v if status == "ok" else "∅" for _, _, status, v in pair]
        if text[1] == text[0]:
            text[1] = "＝左"
        print(json.dumps([i, src, *text], ensure_ascii=False))


def verify_original(labels):
    first = load(PUBLIC / "council-first-reading.json")
    layout = load(council_layout.LEDGER)
    valid = {int(i) for i in first["labels"]}
    invalid = set(layout["repaired_positions"])
    if (
        first["output"] != layout["initial_generations"]
        or valid.intersection(invalid)
        or valid.union(invalid) != set(range(1, len(labels) + 1))
        or len(invalid) != layout["counts"]["repaired"]
        or len(valid) != layout["counts"]["unchanged"]
        or any(labels[int(i) - 1] != pair for i, pair in first["labels"].items())
    ):
        raise ValueError("initial valid sources, order or judgments changed")


def freeze(batch, labels):
    if batch.name == "council":
        verify_original(labels)
    for pair, (_, _, _, _, _, row) in zip(labels, records(batch), strict=True):
        if len(pair) != 2 or not set(pair) <= set("ARUX"):
            raise ValueError("expected two labels")
        for c, (_, _, s, _) in zip(pair, row, strict=True):
            if s != "ok" and c != "X":
                raise ValueError("missing answer")
        if row[0][3] == row[1][3] and pair[0] != pair[1]:
            raise ValueError("different labels for identical response")
    info = {
        "input": load(batch.ledger)["input"],
        "output": digest_answers(batch),
        "labels": labels,
        "protocol": "One AI source-based reading, identity and prompt order hidden, before accessing either checker.",
    }
    if batch.reviews.exists() and load(batch.reviews) != info:
        raise ValueError("preserve labels")
    batch.reviews.write_text(json.dumps(info, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--batch", choices=(*BATCHES, "initial"), default="pair")
    p.add_argument("--generate", choices=("small", "large"))
    p.add_argument("--show", nargs=2, type=int)
    p.add_argument("--labels", nargs="+")
    args = p.parse_args()
    batch = INITIAL if args.batch == "initial" else BATCHES[args.batch]
    if args.generate:
        generate(batch, args.generate)
    elif args.show:
        read(batch, *args.show)
    elif args.labels:
        freeze(batch, args.labels)
