"""Record two length budgets from one actual generation per input.

The short stream is decoded from the first 210 original token IDs. It is not
regenerated, trimmed to valid JSON or selected using any product outcome.
"""

import copy
import os
import time

from scripts.public_eval import exchange_wire as base
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

SHORT = 210
MAXIMUM = 420


def generate(run, size):
    with run.session() as environment, environment.isolated() as wire:
        lock = environment.check()
        require(
            lock["max_tokens"] == MAXIMUM
            and lock["short"] == SHORT
            and lock["batch"] == wire.BATCH,
            "unregistered generation",
        )
        capture(wire, size)


def capture(wire, size):
    stage = "cross"
    arm = "prior"
    BATCH = wire.BATCH
    HOME = wire.HOME
    require(size in wire.SIZES and wire.ARMS == (arm,), "not a paired request")
    if any(os.getenv(k) != "1" for k in ("TRANSFORMERS_OFFLINE", "HF_HUB_OFFLINE")):
        raise ValueError("local only")
    import mlx.core as mx
    from mlx_lm import batch_generate
    from mlx_lm.models.cache import make_prompt_cache
    from mlx_lm.sample_utils import make_sampler

    from meeting_agent.studio.local_planner import checked_model

    samples = wire.source(stage)
    model, tok = checked_model(base.MODEL) if size == "small" else base.checked4()
    mx.set_cache_limit(160 * 1024**2)
    name = wire.dest_name(stage, arm)
    dest = HOME / f"{stage}-{size}-{name}.json"
    seq = [wire.encode(tok, size == "small", wire.payload(row), arm) for row in samples]
    if max(map(len, seq)) > 1800 or not all(
        wire.applies(wire.question(row), len(row[-1])) for row in samples
    ):
        raise ValueError("prompt or eligibility drift")
    prefix = os.path.commonprefix([*seq, wire.encode(tok, size == "small", {}, arm)])
    if not 100 <= len(prefix) < min(map(len, seq)):
        raise ValueError("invalid shared prompt")
    cache = make_prompt_cache(model)
    tick = time.perf_counter()
    mx.eval(model.model(mx.array([prefix]), cache=cache))
    warm = time.perf_counter() - tick
    out = []
    for i in range(0, len(seq), BATCH):
        group = seq[i : i + BATCH]
        stamp = sha(canonical(group))
        target = HOME / f"{stage}-{size}-{name}-{i}.json"
        if not target.exists():
            if dest.exists():
                raise ValueError("missing provenance")
            start = time.perf_counter()
            batch = batch_generate(
                model,
                tok,
                [v[len(prefix) :] for v in group],
                prompt_caches=[copy.deepcopy(cache) for _ in group],
                max_tokens=MAXIMUM,
                verbose=False,
                return_token_ids=True,
                sampler=make_sampler(temp=0),
                completion_batch_size=BATCH,
                prefill_batch_size=BATCH,
            )
            block = [
                {
                    "key": samples[i + j][0],
                    "text": t,
                    "input": len(tokens),
                    "output": len(b),
                    "short": tok.decode(b[:SHORT]),
                    "stream": sha(canonical([int(v) for v in b])),
                    "tokens": [int(v) for v in b],
                    "prefix": len(prefix),
                }
                for j, (tokens, t, b) in enumerate(
                    zip(group, batch.texts, batch.token_ids, strict=True)
                )
            ]
            save(
                target,
                {
                    "input": stamp,
                    "rows": block,
                    "ms": round(1000 * (time.perf_counter() - start + (warm if i == 0 else 0)), 3),
                },
            )
        old = load(target)
        if old["input"] != stamp or any(x.offset != len(prefix) for x in cache):
            raise ValueError("changed shared state")
        for row in old["rows"]:
            require(
                len(row["tokens"]) == row["output"] <= MAXIMUM
                and row["stream"] == sha(canonical(row["tokens"]))
                and row["short"] == tok.decode(row["tokens"][:SHORT])
                and row["text"] == tok.decode(row["tokens"]),
                "changed first stream",
            )
        out.extend(old["rows"])
        print(stage, size, arm, len(out), len(seq), old["ms"], flush=True)
    if [r["key"] for r in out] != [r[0] for r in samples]:
        raise ValueError("order drift")
    save(dest, out)
