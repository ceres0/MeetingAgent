"""Isolated offline encoder benchmark. Pass only source/claim pairs to the classifier."""

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/local/enterprise-v1"
ASSETS = DATA / "ocnli"
REVISION = "d9ec223de448f5570bbb9d9a6378fe4854d0f803"
HASHES = {
    "config.json": "d21c65f8560d2ece85c0696f2260699f19fd72b1667338aa77611905b6abc0ef",
    "tokenizer.json": "41e01adb99802158c5d02c28537198e8f631af1c7f2828b439c6ae810ade35b8",
    "model.safetensors": "6d9587e03235208a6ce14005f697ac4e2e04a992a3aa1294ca2da1afe349e639",
}


def init():
    if os.environ.get("HF_HUB_OFFLINE") != "1" or os.environ.get("TRANSFORMERS_OFFLINE") != "1":
        raise ValueError("local files only")
    for name, digest in HASHES.items():
        path = ASSETS / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("missing local file")
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError("model fingerprint mismatch")
    from tokenizers import Tokenizer
    from transformers import BertForSequenceClassification

    tok = Tokenizer.from_file(str(ASSETS / "tokenizer.json"))
    tok.no_padding()
    tok.no_truncation()
    net = BertForSequenceClassification.from_pretrained(
        ASSETS, local_files_only=True, use_safetensors=True, attn_implementation="eager"
    ).eval()
    if net.config.id2label != {0: "entailment", 1: "neutral", 2: "contradiction"}:
        raise ValueError("different category order")
    return net, tok


def batch_inputs(ids, device):
    import torch

    length = (max(len(x.ids) for x in ids) + 31) // 32 * 32
    if length > 512:
        raise ValueError("do not truncate")

    def padded(values):
        return [*values, *([0] * (length - len(values)))]

    return {
        key: torch.tensor([padded(getattr(v, field)) for v in ids], device=device)
        for key, field in [
            ("input_ids", "ids"),
            ("attention_mask", "attention_mask"),
            ("token_type_ids", "type_ids"),
        ]
    }


def compute(samples, device, batch_size, script):
    import numpy as np
    import torch
    from opencc import OpenCC

    torch.set_num_threads(3)
    net, tok = init()
    net.to(device)
    cc = OpenCC("t2s")
    results = {}
    view = cc.convert if script == "fold" else lambda x: x
    examples = sorted(
        [(tok.encode(view(src), view(summary)), k) for k, src, summary in samples],
        key=lambda v: len(v[0].ids),
    )
    elapsed = []
    with torch.inference_mode():
        for i in range(0, len(examples), batch_size):
            ids, keys = zip(*examples[i : i + batch_size], strict=True)
            tick = time.perf_counter()
            payload = batch_inputs(ids, device)
            output = net(**payload, output_hidden_states=True)
            p = output.logits.float().softmax(-1).cpu().numpy()
            vectors = (
                torch.stack(
                    [x[:, 0, :] for x in (output.hidden_states[8], output.hidden_states[-1])], dim=1
                )
                .float()
                .cpu()
                .numpy()
            )
            if not np.isfinite(p).all() or not np.isfinite(vectors).all():
                raise ValueError("bad model outputs")
            elapsed.append(round((time.perf_counter() - tick) * 1000, 3))
            for k, dist, ctx in zip(keys, p, vectors, strict=True):
                results[k] = (dist, ctx)
            if i % 128 == 0:
                print(script, i, len(samples), elapsed[-1], flush=True)
    return results, elapsed


def run(stage, device, script, batch):
    import numpy as np

    dest = DATA / f"{stage}-bert-{script}.npz"
    if dest.exists():
        raise ValueError("existing scores")
    if stage == "control":
        checks = [
            ("same", "企业仍未批准试点。", "企业并未批准试点。"),
            ("opposite", "企业未获批准。", "企业已经获批。"),
            ("extra", "企业已经提交报告。", "企业下周将获批。"),
        ]
        print({k: v[0].tolist() for k, v in compute(checks, device, batch, script)[0].items()})
        return
    source = (DATA / (stage + "-rows.json")).read_bytes()
    rows = json.loads(source)
    inputs = [
        (v["id"], v["source"], v["claim"]) for v in rows if v["status"] == "ok" and not v["copy"]
    ]
    net, latency = compute(inputs, device, batch, script)
    if len(inputs) != len(net):
        raise ValueError("unexpected collision")
    np.savez_compressed(
        dest,
        digest=hashlib.sha256(source).hexdigest(),
        device=device,
        revision=REVISION,
        ids=np.array(list(net)),
        scores=np.stack([x[0] for x in net.values()]),
        states=np.stack([x[1] for x in net.values()]),
        times=np.array(latency),
        batch=batch,
    )
    print(stage, script, len(inputs), round(sum(latency) / len(inputs), 2), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=["control", "archive", "bridge", "sealed"])
    p.add_argument("script", choices=["raw", "fold"])
    p.add_argument("--device", choices=["cpu", "mps"], default="cpu")
    p.add_argument("--batch", default=16, type=int)
    a = p.parse_args()
    run(a.stage, a.device, a.script, a.batch)
