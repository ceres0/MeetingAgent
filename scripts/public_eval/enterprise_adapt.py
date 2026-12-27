"""CPU/MPS study only. Fine tune the top three BERT blocks, never the meeting generator."""

import argparse
import json
import random
import time

import numpy as np
import torch
from opencc import OpenCC
from safetensors.torch import load_file, save_file

from scripts.public_eval.enterprise_contrasts import contrasts
from scripts.public_eval.enterprise_nli import DATA, batch_inputs, init

CUT = 9
SEED = 20261228


def training(rows, augment):
    output = []
    for r in rows:
        if (
            r["stage"] == "retest"
            or r["label"] not in ("A", "R")
            or r["copy"]
            or r["status"] != "ok"
        ):
            continue
        output.append((r["source"], r["claim"], float(r["label"] == "R"), 3.0 if augment else 1.0))
    if augment:
        output.extend((a, b, float(y), 1.0) for _, a, b, y in contrasts())
    return output


def prepare(net, tok, examples, device, batch):
    converter = OpenCC("t2s")
    enc = [
        (tok.encode(converter.convert(a), converter.convert(b)), i)
        for i, (a, b, *_) in enumerate(examples)
    ]
    order = sorted(enc, key=lambda v: len(v[0].ids))
    batches = []
    net.eval()
    with torch.no_grad():
        for n in range(0, len(order), batch):
            ids, idx = zip(*order[n : n + batch], strict=True)
            p = batch_inputs(ids, device)
            mask = (1 - p["attention_mask"].float()[:, None, None, :]) * (-10000)
            h = net.bert.embeddings(p["input_ids"], token_type_ids=p["token_type_ids"])
            for layer in net.bert.encoder.layer[:CUT]:
                h = layer(h, attention_mask=mask)[0]
            batches.append((idx, h.to("cpu", torch.float16), mask.cpu()))
            if n % 1024 == 0:
                print("features", n, len(order), flush=True)
    return batches


def classify(net, batch, device):
    idx, start, mask = batch
    x = start.to(device, dtype=torch.float32)
    mask = mask.to(device)
    for layer in net.bert.encoder.layer[CUT:]:
        x = layer(x, attention_mask=mask)[0]
    result = net.classifier(net.dropout(net.bert.pooler(x)))
    return torch.logsumexp(result[:, 1:], dim=1) - result[:, 0]


def predict(net, features, n, device):
    result = np.zeros(n)
    net.eval()
    with torch.inference_mode():
        for block in features:
            score = classify(net, block, device)
            result[list(block[0])] = score.cpu().numpy()
    if not np.isfinite(result).all():
        raise ValueError("invalid prediction")
    return result


def evaluate(rows, indices, scores):
    from sklearn.metrics import roc_auc_score

    for name in ("retest", "six"):
        valid = [
            i
            for i, r in enumerate(rows)
            if r["stage"] == "retest"
            and r["label"] in ("A", "R")
            and r["before"] == "pass"
            and r["status"] == "ok"
            and not r["copy"]
            and (name == "retest" or r["domain"] == "issuer")
        ]
        a = scores[[indices.index(i) for i in valid]]
        y = np.array([rows[i]["label"] == "R" for i in valid])
        print(
            name,
            round(roc_auc_score(y, a), 3),
            [tuple(int((m & (a > cut)).sum()) for m in (y, ~y)) for cut in (-1, 0, 1, 2, 3, 4, 5)],
            flush=True,
        )


def main(a):
    device = a.device
    torch.manual_seed(SEED)
    torch.set_num_threads(3)
    rng = random.Random(SEED)
    net, tok = init()
    net.to(device)
    data = json.loads((DATA / (a.stage + "-rows.json")).read_bytes())
    working = [i for i, v in enumerate(data) if v["status"] == "ok" and not v["copy"]]
    test = prepare(
        net, tok, [(data[i]["source"], data[i]["claim"]) for i in working], device, a.batch
    )
    label = "plus" if a.augment else "plain"
    if a.epoch:
        f = DATA / f"adapt-{label}-{a.epoch}.safetensors"
        missing = net.load_state_dict(load_file(f), strict=False)
        if missing.unexpected_keys:
            raise ValueError("unexpected files")
        pred = predict(net, test, len(working), device)
        np.savez_compressed(
            DATA / f"{a.stage}-adapt-{label}-{a.epoch}.npz",
            ids=[data[i]["id"] for i in working],
            votes=pred,
        )
        return
    if a.stage != "archive":
        raise ValueError("do not train on the evaluation splits")
    train = training(data, a.augment)
    feats = prepare(net, tok, train, device, a.batch)
    for p in net.parameters():
        p.requires_grad_(False)
    for m in (net.bert.encoder.layer[CUT:], net.bert.pooler, net.classifier):
        for p in m.parameters():
            p.requires_grad_(True)
    tuned = {k: v for k, v in net.named_parameters() if v.requires_grad}
    optim = torch.optim.AdamW(tuned.values(), lr=2e-5, weight_decay=0.01, foreach=False)
    print("train", len(train), sum(x.numel() for x in tuned.values()), flush=True)
    for ep in range(1, 4):
        net.train()
        order = list(range(len(feats)))
        rng.shuffle(order)
        losslog = []
        start = time.perf_counter()
        for i in order:
            opt = feats[i]
            optim.zero_grad(set_to_none=True)
            logits = classify(net, opt, device)
            target = torch.tensor([train[n][2] for n in opt[0]], device=device)
            importance = torch.tensor(
                [train[n][3] * (1.8 if train[n][2] else 1.0) for n in opt[0]], device=device
            )
            loss = torch.nn.functional.binary_cross_entropy_with_logits(
                logits, target, weight=importance
            )
            loss.backward()
            torch.nn.utils.clip_grad_norm_(tuned.values(), 1.0, foreach=False)
            optim.step()
            losslog.append(loss.item())
        if not np.isfinite(losslog).all():
            raise ValueError("training unstable")
        output = DATA / f"adapt-{label}-{ep}.safetensors"
        if output.exists():
            raise ValueError("preserve weights")
        save_file({k: v.detach().cpu() for k, v in tuned.items()}, output)
        print(
            "epoch",
            ep,
            round(np.mean(losslog), 3),
            round(time.perf_counter() - start, 2),
            flush=True,
        )
        prediction = predict(net, test, len(working), device)
        evaluate(data, working, prediction)
        np.savez_compressed(
            DATA / f"archive-adapt-{label}-{ep}.npz",
            ids=[data[i]["id"] for i in working],
            votes=prediction,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--augment", action="store_true")
    p.add_argument("--stage", default="archive", choices=["archive", "bridge", "sealed"])
    p.add_argument("--device", default="mps", choices=["cpu", "mps"])
    p.add_argument("--batch", type=int, default=16)
    p.add_argument("--epoch", type=int, choices=[1, 2, 3])
    main(p.parse_args())
