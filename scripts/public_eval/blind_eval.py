"""Identical generation replay through the real lexical and claim-level checks."""

import argparse
import json
from collections import Counter

from meeting_agent.studio.claim_guard import ClaimGuard
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from scripts.public_eval.blind_read import STAGES, labeled
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load


class Replay:
    def __init__(self, quoted, text, vector):
        self.args = ([quoted], text)
        self.vector = vector

    def score(self, sources, claim):
        if self.args != (sources, claim):
            raise ValueError("inference input drift")
        return self.vector


def verdict(src, text, net):
    try:
        check_values([{"text": text, "refs": ["t1"]}], {"t1": {"id": "t1", "text": src}})
    except AgentError as exc:
        return str(exc)
    guard = ClaimGuard(net)
    risk = guard.review(text, [src])
    if guard.failed:
        raise ValueError("model replay failed")
    return risk or "pass"


def scores(stage, tag):
    data = {}
    for mode in ("int8", "full"):
        packet = load(WORK / f"{stage}-{mode}.json")
        if packet["generations"] != load(PUBLIC / f"blind-{stage}-review.json")["generations"]:
            raise ValueError("NLI results on different outputs")
        data[mode] = packet["rows"]
    srcs = {r[0]: r[1] for r in load(WORK / (stage + ".json"))}
    rows = []
    for i, j, key, src, name, status, claim, label in labeled(stage):
        entry = {
            "index": i,
            "side": j,
            "key": key,
            "domain": srcs[key],
            "model": name,
            "label": label,
            "status": status,
            "exact": bool(claim) and norm(claim) == norm(src),
        }
        if label != "X":
            if status != "ok":
                raise ValueError("invalid answer")
            entry["rules"] = verdict(src, claim, None)
            for n, pairs in data.items():
                entry[n] = verdict(src, claim, Replay(src, claim, pairs[key + name][0]))
        rows.append(entry)
    dest = WORK / f"{stage}-results-{tag}.json"
    if dest.exists() and load(dest) != rows:
        raise ValueError("preserve previous scores")
    dest.write_text(json.dumps(rows))
    for mode in ("rules", "int8", "full"):
        print(stage, tag, mode, Counter((r["label"], r.get(mode, "pass") != "pass") for r in rows))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=STAGES)
    p.add_argument("tag", choices=["baseline", "first", "second", "final", "candidate"])
    args = p.parse_args()
    scores(args.stage, args.tag)
