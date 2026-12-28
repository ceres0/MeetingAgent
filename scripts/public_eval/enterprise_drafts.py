"""Check the actual one-utterance compression endpoint with recorded first replies.

Only the shipped 1.7B model can be the local rewrite engine. The optional
entailment checker is run from its verified local directory, never mocked.
No generation, remote requests, evidence text or model scores are exported.
"""

import argparse
import json
import statistics
import time
from collections import Counter
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio.entailment import LocalEntailment
from meeting_agent.studio.rewrite import RewriteRequest, rewrite
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_generate import STUDIES, panel, receipt


def quantiles(ms):
    return {
        "n": len(ms),
        "p50": round(statistics.median(ms), 3),
        "p95": round(sorted(ms)[int(0.95 * len(ms))], 3),
        "total": round(sum(ms), 2),
    }


class Recorded:
    def __init__(self, source, raw):
        self.source = source
        self.raw = raw
        self.calls = 0

    def complete(self, text):
        if text != self.source or self.calls:
            raise ValueError("unexpected generator reuse")
        self.calls += 1
        return self.raw


class Meter:
    def __init__(self, net):
        self.net = net
        self.ns = []
        self.skipped = 0
        self.tokens = 0
        self.calls = 0

    def score(self, sources, claim):
        self.calls += 1
        start = time.perf_counter_ns()
        scores = self.net.score(sources, claim)
        elapsed = time.perf_counter_ns() - start
        if scores is None:
            self.skipped += 1
        else:
            self.ns.append(elapsed / 1e6)
            self.tokens += len(self.net.tokenizer.encode("\n".join(sources), claim).ids)
        return scores


def replay(stage, net):
    original = load(receipt(stage))
    hashes, rows = panel(stage)
    if hashes != original["generations"]:
        raise ValueError("changed model answers")
    costs = {}
    for mode in ("plain", "optional"):
        meter = Meter(net)
        count = Counter()
        flags = []
        for (_, _, source, pair), labels in zip(rows, original["labels"], strict=True):
            index = next(i for i, option in enumerate(pair) if option[0] == "small")
            _, raw, _, text = pair[index]
            label = labels[index]
            doc = {
                "revision": 0,
                "source_revision": "0" * 64,
                "content_revision": 0,
                "turns": [{"id": "t1", "text": source}],
            }
            payload = RewriteRequest(
                ref="t1", source_revision=doc["source_revision"], base_revision=0
            )
            engine = Recorded(source, raw)
            out = rewrite(doc, payload, engine, meter if mode == "optional" else None)
            if engine.calls != 1 or out.get("claim_checks", {}).get("failed"):
                raise ValueError("optional pipeline failed")
            show = out["state"] == "draft"
            if show and (label == "X" or out["items"][0]["text"] != text):
                raise ValueError("invalid draft")
            count[label] += 1
            count["draft_" + label] += show
            count["shown"] += show
            if not show:
                count["source_only_" + out["code"]] += 1
            flags.append("1" if show else "0")
        if meter.calls != len(meter.ns) + meter.skipped:
            raise ValueError("unaccounted attempts")
        costs[mode] = {
            "tally": dict(count),
            "visible": "".join(flags),
            "attempts": meter.calls,
            "skipped": meter.skipped,
            "tokens": meter.tokens,
            "ms": quantiles(meter.ns) if meter.ns else None,
        }
    report = {
        "stage": stage,
        "version": __version__,
        "input": original["input"],
        "generation": hashes["small"],
        "modes": costs,
    }
    path = PUBLIC / f"enterprise-draft-{stage}-{__version__.replace('.', '')}.json"
    if path.exists():
        saved = load(path)
        for mode, r in costs.items():
            r["ms"] = saved["modes"][mode]["ms"]
        if report != saved:
            raise ValueError("changed outcomes")
    else:
        path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    for mode, t in costs.items():
        c = t["tally"]
        print(
            stage,
            __version__,
            mode,
            c.get("draft_R", 0),
            c.get("draft_A", 0),
            c.get("draft_U", 0),
            t["attempts"],
            t["skipped"],
            t["tokens"],
            t["ms"],
        )
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=STUDIES)
    p.add_argument("--model", type=Path, required=True)
    a = p.parse_args()
    replay(a.stage, LocalEntailment(a.model))
