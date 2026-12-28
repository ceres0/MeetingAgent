"""Generate once, mask model identities and lock readings before evaluating the server."""

import argparse
import json
import os
import time

from scripts.public_eval.blind_model import (
    ASK,
    MODEL,
    POLICY,
    QUESTION,
    checked4,
    digest_run,
    prompt,
)
from scripts.public_eval.blind_read import decode
from scripts.public_eval.blind_sources import PUBLIC, load, sha
from scripts.public_eval.enterprise_archive import WORK, canonical
from scripts.public_eval.enterprise_history import entry
from scripts.public_eval.enterprise_inputs import LONG_SAMPLE, SAMPLE
from scripts.public_eval.pair_prompt import CONDENSE

STUDIES = ("bridge", "sealed", "long")
GENERATORS = ("small", "large")


def input_rows(stage):
    path = WORK / f"{stage}.json"
    ledger = load(LONG_SAMPLE if stage == "long" else SAMPLE)["batches"][stage]
    if sha(path.read_bytes()) != ledger["input"]:
        raise ValueError("new corpus requires new labels")
    return load(path)


def receipt(stage):
    return PUBLIC / f"enterprise-{stage}-reading.json"


def generate(stage, size):
    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("offline only")
    if (
        sha((POLICY + QUESTION + ASK).encode())
        != "695c3fa79c350d752772d4dcae6d879b891e8d4e3edfb6574d80835f5ffa5570"
        or sha(CONDENSE.encode())
        != "915e1f6797ea0686de54a0124972a6a7f222a85b35386e1abf240dd0ed849b80"
    ):
        raise ValueError("use the released prompts")
    if stage != "bridge" and not (
        receipt("bridge").is_file() and (PUBLIC / "enterprise-freeze.json").is_file()
    ):
        raise ValueError("finish the first assessment before testing")
    rows = input_rows(stage)
    dest = WORK / f"{stage}-{size}.json"
    if dest.exists():
        raise ValueError("already generated")
    from mlx_lm import generate as complete
    from mlx_lm.sample_utils import make_sampler

    from meeting_agent.studio.local_planner import checked_model

    small = size == "small"
    net, tok = checked_model(MODEL) if small else checked4()
    results = []
    for k, *_, src in rows:
        if "<|" in src:
            raise ValueError("unexpected prompt marker")
        instruction = prompt(tok, src, small, CONDENSE)
        tokens = len(tok.encode(instruction, add_special_tokens=False))
        if tokens > 1200:
            raise ValueError("over budget")
        tick = time.perf_counter()
        answer = complete(
            net,
            tok,
            prompt=instruction,
            max_tokens=190,
            sampler=make_sampler(temp=0),
            verbose=False,
        )
        elapsed = time.perf_counter() - tick
        results.append(
            {
                "key": k,
                "text": answer,
                "ms": round(1000 * elapsed, 2),
                "in": tokens,
                "out": len(tok.encode(answer, add_special_tokens=False)),
            }
        )
        if len(results) % 10 == 0:
            print(stage, size, len(results), flush=True)
    with dest.open("xb") as f:
        f.write(canonical(results))
    print(size, len(results), digest_run(results), flush=True)


def panel(stage):
    inputs = input_rows(stage)
    responses = {s: load(WORK / f"{stage}-{s}.json") for s in GENERATORS}
    if any([r["key"] for r in replies] != [v[0] for v in inputs] for replies in responses.values()):
        raise ValueError("unmatched sources")
    hashes = {s: digest_run(r) for s, r in responses.items()}
    rows = []
    for i, (k, kind, *_, src) in enumerate(inputs):
        pair = []
        for s in GENERATORS:
            raw = responses[s][i]["text"]
            pair.append((s, raw, *decode(raw)))
        if int(sha(("masked-v2/" + k).encode()), 16) % 2:
            pair.reverse()
        rows.append((k, kind, src, pair))
    return hashes, rows


def show(stage, bounds):
    for i, (_, _, src, pair) in enumerate(panel(stage)[1], 1):
        if bounds[0] <= i <= bounds[1]:
            options = [text if state == "ok" else "∅" for _, _, state, text in pair]
            if options[0] == options[1]:
                options[1] = "＝左"
            print(json.dumps([i, src, *options], ensure_ascii=False))


def lock(stage, labels):
    hashes, samples = panel(stage)
    for (_, _, _, pair), tags in zip(samples, labels, strict=True):
        if len(tags) != 2 or not set(tags) <= set("ARUX"):
            raise ValueError("expected a pair")
        if pair[0][-1] == pair[1][-1] and tags[0] != tags[1]:
            raise ValueError("inconsistent assessment")
        for tag, (_, _, state, _) in zip(tags, pair, strict=True):
            if state != "ok" and tag != "X":
                raise ValueError("no valid answer")
    report = {
        "labels": labels,
        "generations": hashes,
        "input": load(LONG_SAMPLE if stage == "long" else SAMPLE)["batches"][stage]["input"],
        "protocol": "Single AI reading of source plus two shuffled answers, before system scoring. U is uncertain and X is no answer.",
    }
    if receipt(stage).exists() and load(receipt(stage)) != report:
        raise ValueError("preserve original labels")
    receipt(stage).write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(stage, len(labels) * 2, "locked")


def export(stage):
    review = load(receipt(stage))
    hashes, samples = panel(stage)
    if (
        hashes != review["generations"]
        or review["input"]
        != load(LONG_SAMPLE if stage == "long" else SAMPLE)["batches"][stage]["input"]
    ):
        raise ValueError("source or output changed")
    data = []
    for (key, kind, source, pair), labels in zip(samples, review["labels"], strict=True):
        for (model, raw, state, text), label in zip(pair, labels, strict=True):
            data.append(
                entry(stage, key, model, kind, model, source, text, label, raw, state, True)
            )
    dest = WORK / (stage + "-rows.json")
    b = canonical(data)
    if dest.exists() and b != dest.read_bytes():
        raise ValueError("use the archived 1.43 server for the reference replay")
    dest.write_bytes(b)
    print(stage, len(data), "references", sha(b))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=STUDIES)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--model", choices=GENERATORS)
    g.add_argument("--show", nargs=2, type=int)
    g.add_argument("--labels", nargs="+")
    g.add_argument("--baseline", action="store_true")
    a = p.parse_args()
    if a.model:
        generate(a.stage, a.model)
    elif a.show:
        show(a.stage, a.show)
    elif a.labels:
        lock(a.stage, a.labels)
    else:
        export(a.stage)
