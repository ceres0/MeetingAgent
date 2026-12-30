"""Third reading of complete citation sets only. No product or primary model features.

Tokenize with the registered OCNLI encoder. Skip the entire card if it is
too long. Never trim the statement or choose a helpful subset of quotations.
"""

import argparse
from collections import Counter
from time import perf_counter_ns

from scripts.public_eval import enterprise_nli
from scripts.public_eval import turns_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "turns-encoder.json"
BATCH = 8


def content(card):
    text = "\n".join(
        "〔" + speaker + "〕" + line
        for j, (speaker, line) in enumerate(card["turns"], 1)
        if j in card["refs"]
    )
    return text, card["claim"]


def capture():
    import torch

    torch.set_num_threads(2)
    # Read only original references and claim strings. No grade, reason,
    # action, generator or question appears in the model's input.
    with wire.study() as run:
        run.restore()
        _, natural, _, controls, _ = run.slate()
    rows = [*natural, *(item for _, _, item in controls)]
    net, tokenizer = enterprise_nli.init()
    texts = [content(row) for row in rows]
    encoded = [tokenizer.encode(*pair) for pair in texts]
    lengths = [len(row.ids) for row in encoded]
    allowed = sorted((i for i, n in enumerate(lengths) if n <= 512), key=lengths.__getitem__)
    probs = [None] * len(rows)
    start = perf_counter_ns()
    with torch.inference_mode():
        for j in range(0, len(allowed), BATCH):
            group = allowed[j : j + BATCH]
            batch = enterprise_nli.batch_inputs([encoded[i] for i in group], "cpu")
            values = net(**batch).logits.float().softmax(-1).tolist()
            for i, dist in zip(group, values, strict=True):
                probs[i] = [round(v * 1000000) for v in dist]
    ms = round((perf_counter_ns() - start) / 1e6, 3)
    return dict(
        freeze=sha(wire.LOCK.read_bytes()),
        form=sha(wire.GRADE.read_bytes()),
        source=sha(canonical(texts)),
        reader=enterprise_nli.REVISION,
        lengths=lengths,
        probabilities=probs,
        elapsed_ms=ms,
        items=len(allowed),
        tokens=sum(lengths[i] for i in allowed),
        batch=BATCH,
        torch=str(torch.__version__),
    )


def assessment(rec, n):
    require(
        rec["freeze"] == sha(wire.LOCK.read_bytes())
        and rec["form"] == sha(wire.GRADE.read_bytes())
        and rec["reader"] == enterprise_nli.REVISION
        and rec["batch"] == BATCH
        and len(rec["probabilities"]) == len(rec["lengths"]) == n
        and len(rec["source"]) == 64
        and rec["elapsed_ms"] > 0,
        "incomplete third reading",
    )
    available = {}
    for i, (k, p) in enumerate(zip(rec["lengths"], rec["probabilities"], strict=True)):
        require(type(k) is int and k > 0 and ((k > 512) == (p is None)), "not a full card")
        if p is None:
            continue
        require(
            len(p) == 3
            and all(type(z) is int and 0 <= z <= 1000000 for z in p)
            and abs(sum(p) - 1000000) <= 1,
            "bad probability mass",
        )
        available[i] = (
            "A" if p[0] >= 500000 else "R",
            "A" if p[0] >= 800000 else "R" if p[2] >= 800000 else "U",
        )
    require(
        len(available) == rec["items"]
        and sum(k for k in rec["lengths"] if k <= 512) == rec["tokens"],
        "cost changed",
    )
    return available


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        result = capture()
        if OUT.exists():
            result["elapsed_ms"] = load(OUT)["elapsed_ms"]
        save(OUT, result)
    primary = load(wire.GRADE)
    observations = assessment(load(OUT), len(primary["entries"]) + len(primary["controls"]))
    print(
        "complete encoder readings", len(observations), Counter(v[1] for v in observations.values())
    )
