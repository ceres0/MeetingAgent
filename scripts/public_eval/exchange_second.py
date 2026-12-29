"""Batch two independent label orders. Reuse the common prefix, never a verdict.

The root cache only contains the fixed rubric. Branch once for each distinct
exchange and claim; fork again for the two alternatives before projecting the
last real token. Validate both permutations against independent forward passes.
"""

import argparse
import os
import time
from pathlib import Path

from scripts.public_eval.exchange_readers import (
    HOME,
    assets,
    canonical,
    examples,
    load,
    prompt,
    save,
    sha,
)
from scripts.public_eval.exchange_wire import masked

BATCH = 6


def branch(net, old, n):
    import mlx.core as mx

    def grow(v):
        if isinstance(v, list):
            return [grow(t) for t in v]
        if isinstance(v, tuple):
            return tuple(grow(t) for t in v)
        if hasattr(v, "shape"):
            return mx.repeat(v, n, axis=0)
        return v

    new = net.make_cache()
    for layer, previous in zip(new, old, strict=True):
        layer.state = grow(previous.state)
    return new


def sequence(tok, row, reverse):
    msg = (
        "<|im_start|>user\n"
        + prompt(row, reverse)
        + "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )
    return tok.encode(msg, add_special_tokens=False)


def solve(folder, stage, rows):
    if any(os.getenv(k) != "1" for k in ("TRANSFORMERS_OFFLINE", "HF_HUB_OFFLINE")):
        raise ValueError("offline only")
    import mlx.core as mx
    from mlx_lm import load as local_load

    source = assets(folder, "q35")
    model, tok = local_load(
        str(source), tokenizer_config={"trust_remote_code": False, "local_files_only": True}
    )
    net = model.language_model
    if not net.args.tie_word_embeddings:
        raise ValueError("unexpected projection")
    labels = [tok.encode(x, add_special_tokens=False) for x in ("A", "B")]
    if not all(len(x) == 1 for x in labels):
        raise ValueError("token mapping")
    labels = mx.array([x[0] for x in labels])
    mx.set_cache_limit(128 * 1024**2)
    seq = [sequence(tok, r, m) for r in rows for m in (False, True)]
    if max(map(len, seq)) > 1800:
        raise ValueError("unexpected reader input")
    cut = len(
        os.path.commonprefix([*seq, sequence(tok, {"turns": [], "refs": [], "claim": ""}, False)])
    )
    signature = sha(canonical(seq))
    directory = HOME / (stage + "-review")
    directory.mkdir(exist_ok=True, parents=True, mode=0o700)
    pair_cut = [len(os.path.commonprefix(seq[k : k + 2])) for k in range(0, len(seq), 2)]
    if cut < 64 or min(pair_cut) <= cut:
        raise ValueError("prompt boundaries")
    start = time.perf_counter()
    root = net.make_cache()
    mx.eval(net.model(mx.array([seq[0][:cut]]), cache=root))
    setup = time.perf_counter() - start
    total = 0
    tokens = cut
    votes = [None] * len(seq)
    keys = sorted(range(len(rows)), key=lambda i: pair_cut[i])
    for n in range(0, len(rows), BATCH):
        group = keys[n : n + BATCH]
        low = pair_cut[group[0]]
        texts = [seq[i * 2][cut:low] for i in group]
        indices = [2 * i + j for i in group for j in (0, 1)]
        tails = [seq[j][low:] for j in indices]
        tokens += sum(map(len, texts)) + sum(map(len, tails))
        dest = directory / f"chunk-{n}.json"
        if not dest.exists():
            tick = time.perf_counter()
            shared = branch(net, root, len(group))
            mx.eval(net.model(mx.array(texts), cache=shared))
            both = branch(net, shared, 2)
            width = max(map(len, tails))
            inputs = mx.array([v + [0] * (width - len(v)) for v in tails])
            hidden = net.model(inputs, cache=both)[
                mx.arange(len(indices)), mx.array([len(x) - 1 for x in tails]), :
            ]
            logits = net.model.embed_tokens.as_linear(hidden)[:, labels].astype(mx.float32)
            values = (logits[:, 1] - logits[:, 0]).tolist()
            measured = time.perf_counter() - tick + (setup if n == 0 else 0)
            if not n:
                for i in (0, 1, -1):
                    check = net(mx.array([seq[indices[i]]]))[0, -1, labels].astype(mx.float32)
                    if abs(float(check[1] - check[0]) - values[i]) > 1.1:
                        raise ValueError("cache and direct checks differ")
            save(dest, {"input": signature, "scores": values, "ms": round(measured * 1000, 2)})
        block = load(dest)
        if block["input"] != signature:
            raise ValueError("review changed")
        total += block["ms"]
        for idx, v in zip(indices, block["scores"], strict=True):
            votes[idx] = v * (-1 if idx % 2 else 1)
        if n % 30 == 0:
            print(
                stage, n + len(group), len(rows), round(time.perf_counter() - start, 2), flush=True
            )
    output = {
        "input": signature,
        "calls": len(seq),
        "tokens": sum(map(len, seq)),
        "after_cache": tokens,
        "ms": round(total, 2),
        "rows": [[r["key"], votes[2 * i], votes[2 * i + 1]] for i, r in enumerate(rows)],
    }
    save(directory / "result.json", output)
    print("reviewed", stage, len(rows), output["ms"])
    return output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("stage", choices=("audit", "dev", "test", "source"))
    args = p.parse_args()
    if args.stage == "source":
        from scripts.public_eval.exchange_anchors import cases

        items = cases("test")
    elif args.stage == "audit":
        items = examples()
    else:
        items = masked(args.stage)
    run = solve(args.folder, args.stage, items)
    if args.stage == "audit":
        orig = load(HOME / "known-reader-q35/result.json")
        if run["input"] != orig["input"]:
            raise ValueError("different prompt")
        print(
            "same labels",
            sum(
                (a + b > 0) == (c + d > 0)
                for (_, a, b), (_, c, d) in zip(run["rows"], orig["rows"], strict=True)
            ),
        )


if __name__ == "__main__":
    main()
