"""Regenerate the earlier default and strict choices with the exact 1.47 install."""

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio.qualifiers import changes, margin, pooled
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_modes import BATCHES, arm
from scripts.public_eval.enterprise_replay import quantiles
from scripts.public_eval.route_web import HOME

DATA = HOME / "development.json"


def freeze():
    if __version__ != "1.47.0":
        raise ValueError("use the 1.47 package")
    samples = []
    for stage in BATCHES:
        default, advice = arm(stage, False)
        strict, _ = arm(stage, True)
        for d, s, w in zip(default, strict, advice, strict=True):
            if any(d[k] != s[k] for k in ("key", "source", "claim", "label", "short", "model")):
                raise ValueError("unpaired historical example")
            samples.append({**d, "strict": s["before"], "warn": w, "batch": stage})
    HOME.mkdir(parents=True, exist_ok=True)
    if not DATA.exists():
        DATA.write_bytes(canonical(samples))
    if DATA.read_bytes() != canonical(samples):
        raise ValueError("historical drift")
    print(len(samples), sha(DATA.read_bytes()))


def count(rows, pick):
    counts = Counter(r["label"] for r in rows if pick(r))
    return [counts[x] for x in "RAU"]


def groups(rows):
    return {
        "all": rows,
        "issuer": [r for r in rows if r["domain"] in ("issuer", "pdf", "web")],
        "retest": [r for r in rows if r["stage"] == "retest"],
        **{k: [r for r in rows if r["batch"] == k] for k in BATCHES},
    }


def diagnostic(net):
    rows = load(DATA)
    latencies = []
    tokens = 0
    for r in rows:
        if not r["warn"]:
            continue
        s, t = r["source"], r["claim"]
        r["score"] = margin(pooled(changes(s, t, scoped=True)))
        start = time.perf_counter()
        p = net.score([s], t)
        latencies.append((time.perf_counter() - start) * 1000)
        if p is None:
            raise ValueError("input too long")
        r["probs"] = p
        tokens += len(net.tokenizer.encode(s, t).ids)
    report = {
        "data": sha(DATA.read_bytes()),
        "calls": len(latencies),
        "tokens": tokens,
        "ms": quantiles(latencies),
        "order": ["extra_R", "extra_A", "extra_U"],
        "groups": {},
    }
    for label, pop in groups(rows).items():
        vals = [r for r in pop if r["warn"]]
        stats = {
            "n": len(pop),
            "A": sum(r["label"] == "A" for r in pop),
            "strict": count(vals, lambda r: True),
            "numeric": count(vals, lambda r: r["strict"].startswith("measure_")),
            "contradiction": count(vals, lambda r: r["probs"][2] >= 0.5),
            "neutral_or_contradiction": count(vals, lambda r: r["probs"][0] < 0.5),
            "margins": {
                str(z): count(vals, lambda r, cut=z: r["score"] >= cut) for z in (1, 2, 3, 4, 5, 6)
            },
        }
        report["groups"][label] = stats
        print(label, stats)
    print("extra ONNX attempts", len(latencies), tokens, report["ms"])
    p = PUBLIC / "route-baselines.json"
    if p.exists():
        report["ms"] = load(p)["ms"]
        if report != load(p):
            raise ValueError("changed decisions")
    else:
        p.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", type=Path)
    a = p.parse_args()
    if a.model:
        from meeting_agent.studio.entailment import LocalEntailment

        diagnostic(LocalEntailment(a.model))
    else:
        freeze()
