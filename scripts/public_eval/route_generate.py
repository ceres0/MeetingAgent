"""Fixed greedy generation and masked reading without scoring the new set.

Each sample gets an independent context. Share only the invariant prefix of
the instruction; the function never puts a document into the shared cache.
"""

import argparse
import copy
import json
import os
import time
from pathlib import Path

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
from scripts.public_eval.enterprise_archive import PUBLIC, WORK, canonical, load, sha
from scripts.public_eval.pair_prompt import CONDENSE
from scripts.public_eval.route_inputs import HOME, SAMPLE_FILE

LOCK = PUBLIC / "route-freeze.json"
GRADE = PUBLIC / "route-readings.json"
GENERATORS = ("small", "large")
BATCH = 8


def source():
    path = HOME / "test.json"
    if sha(path.read_bytes()) != load(SAMPLE_FILE)["input"]:
        raise ValueError("unrecognized answers")
    return load(path)


def prefixes(tok, small, samples):
    def codes(text):
        if "<|" in text:
            raise ValueError("prompt marker")
        ids = tok.encode(prompt(tok, text, small, CONDENSE), add_special_tokens=False)
        if len(ids) > 1200:
            raise ValueError("prompt too long")
        return ids

    seq = [codes(row[-1]) for row in samples]
    empty = codes("")
    # End before the first variable token; also keep at least one token for
    # the actual model invocation, including on a degenerate short input.
    prefix = os.path.commonprefix([empty, *seq])
    if len(prefix) < 100 or len(prefix) >= min(map(len, seq)):
        raise ValueError("unexpected prefix")
    return prefix, seq


def generate(size, smoke=False):
    if os.getenv("HF_HUB_OFFLINE") != "1" or os.getenv("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("offline only")
    if (
        sha((POLICY + QUESTION + ASK).encode())
        != "695c3fa79c350d752772d4dcae6d879b891e8d4e3edfb6574d80835f5ffa5570"
        or sha(CONDENSE.encode())
        != "915e1f6797ea0686de54a0124972a6a7f222a85b35386e1abf240dd0ed849b80"
    ):
        raise ValueError("different prompt")
    dest = HOME / f"test-{size}.json"
    if not smoke:
        if dest.exists():
            raise ValueError("preserve original outputs")
        frozen = load(LOCK)
        if (
            frozen["batch"] != BATCH
            or sha(Path(__file__).read_bytes())
            != frozen["files"]["scripts/public_eval/route_generate.py"]
        ):
            raise ValueError("generation drift")
    import mlx.core as mx
    from mlx_lm import batch_generate
    from mlx_lm.models.cache import make_prompt_cache
    from mlx_lm.sample_utils import make_sampler

    from meeting_agent.studio.local_planner import checked_model

    samples = load(WORK / "bridge.json")[: 2 * BATCH] if smoke else source()
    small = size == "small"
    model, tok = checked_model(MODEL) if small else checked4()
    prefix, seq = prefixes(tok, small, samples)
    t = time.perf_counter()
    cache = make_prompt_cache(model)
    hidden = model.model(mx.array([prefix]), cache=cache)
    mx.eval(hidden)
    warm = time.perf_counter() - t
    result = []
    # No retry of a completed batch; an interrupted run may only resume on
    # the next untouched group with its original prompt identity.
    for offset in range(0, len(seq), BATCH):
        group = seq[offset : offset + BATCH]
        file = HOME / f"first-{size}-{offset}.json"
        fingerprint = sha(canonical(group))
        if not smoke and file.exists():
            stored = load(file)
            if stored["prompt"] != fingerprint:
                raise ValueError("prompt mismatch")
            result.extend(stored["rows"])
            continue
        start = time.perf_counter()
        reply = batch_generate(
            model,
            tok,
            [s[len(prefix) :] for s in group],
            prompt_caches=[copy.deepcopy(cache) for _ in group],
            max_tokens=190,
            verbose=False,
            return_token_ids=True,
            sampler=make_sampler(temp=0),
            completion_batch_size=BATCH,
            prefill_batch_size=BATCH,
        )
        ms = round(1000 * (time.perf_counter() - start), 3)
        block = []
        for j, (s, text, ids) in enumerate(zip(group, reply.texts, reply.token_ids, strict=True)):
            block.append(
                {
                    "key": samples[offset + j][0],
                    "text": text,
                    "in": len(s),
                    "out": len(ids),
                    "prefix": len(prefix),
                    "batch_ms": ms if j == 0 else 0,
                    "warm_ms": round(1000 * warm, 3) if offset + j == 0 else 0,
                }
            )
        if not smoke:
            with file.open("xb") as stream:
                stream.write(canonical({"rows": block, "prompt": fingerprint}))
        result.extend(block)
        if any(k.offset != len(prefix) for k in cache):
            raise ValueError("shared prefix mutated")
        print(size, len(result), len(samples), ms, flush=True)
    if smoke:
        old = load(WORK / f"bridge-{size}.json")[: len(result)]
        print(
            "earlier batch",
            len(result),
            "same text",
            sum(r["text"] == s["text"] for r, s in zip(result, old, strict=True)),
            "valid",
            sum(decode(r["text"])[0] == "ok" for r in result),
            "prefix",
            len(prefix),
            "warm",
            round(warm, 3),
        )
    else:
        if [r["key"] for r in result] != [r[0] for r in samples]:
            raise ValueError("wrong order")
        if GRADE.exists() and load(GRADE)["generations"][size] != digest_run(result):
            raise ValueError("different outputs require independent readings")
        with dest.open("xb") as out:
            out.write(canonical(result))
        print(size, digest_run(result))


def panel():
    inputs = source()
    outputs = {k: load(HOME / f"test-{k}.json") for k in GENERATORS}
    rows = []
    if any([v["key"] for v in group] != [x[0] for x in inputs] for group in outputs.values()):
        raise ValueError("unpaired")
    for i, row in enumerate(inputs):
        pair = []
        for size in GENERATORS:
            raw = outputs[size][i]["text"]
            pair.append((size, raw, *decode(raw)))
        if int(sha(("route-shuffle/" + row[0]).encode()), 16) % 2:
            pair.reverse()
        rows.append((row, pair))
    return {k: digest_run(v) for k, v in outputs.items()}, rows


def display(reverse):
    for i, (row, pair) in enumerate(panel()[1], 1):
        group = [c if state == "ok" else "∅" for _, _, state, c in pair]
        if reverse:
            group.reverse()
        if group[0] == group[1]:
            group[1] = "＝左"
        print(json.dumps([i, row[-1], *group], ensure_ascii=False))


def lock():
    stamps, pairs = panel()
    out = {"input": load(SAMPLE_FILE)["input"], "generations": stamps}
    for code, label in [("p", "primary"), ("q", "second")]:
        data = load(HOME / f"test-{code}-labels.json")
        tags = data["labels"]
        if isinstance(tags, str):
            tags = tags.split()
        if code == "q":
            tags = [s[::-1] for s in tags]
        for (_, pair), t in zip(pairs, tags, strict=True):
            if not set(t) <= set("ARUX") or len(t) != 2:
                raise ValueError("invalid labels")
            if pair[0][-1] == pair[1][-1] and t[0] != t[1]:
                raise ValueError("duplicate label drift")
            if any((s == "ok") == (c == "X") for (_, _, s, _), c in zip(pair, t, strict=True)):
                raise ValueError("state drift")
        out[label] = tags
        if code == "p":
            basis = data["basis_only"]
            if len(basis) != len(set(basis)) or not all(
                1 <= i <= len(tags) * 2 and "".join(tags)[i - 1] == "R" for i in basis
            ):
                raise ValueError("invalid exclusion")
            out["basis_only"] = sorted(basis)
    if GRADE.exists():
        if load(GRADE) != out:
            raise ValueError("readings changed")
    else:
        with GRADE.open("x") as f:
            f.write(json.dumps(out, sort_keys=True, indent=2) + "\n")
    print("locked", len(pairs) * 2)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--smoke", choices=GENERATORS)
    g.add_argument("--generate", choices=GENERATORS)
    g.add_argument("--display", choices=("p", "q"))
    g.add_argument("--lock", action="store_true")
    a = p.parse_args()
    if a.lock:
        lock()
    elif a.display:
        display(a.display == "q")
    else:
        generate(a.smoke or a.generate, smoke=bool(a.smoke))
