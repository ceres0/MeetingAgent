"""Compare constrained prompts and guard decisions after the hidden-order reading."""

import argparse
import hashlib
import json
import re
from collections import Counter

from meeting_agent.studio.entailment import LocalEntailment
from scripts.public_eval.claim_report import PUBLIC, WORK, row_flags
from scripts.public_eval.claim_transfer import flipped

OUT = PUBLIC / "claim-paired-results.json"
LABELS = PUBLIC / "claim-second.json"


def comparable(s):
    return re.sub(r"[\W_]+", "", s)


def calculate():
    model = LocalEntailment(WORK)
    labels = json.loads(LABELS.read_text())
    base = (WORK / "transfer.json").read_bytes()
    data = (WORK / "paired.json").read_bytes()
    if (
        hashlib.sha256(base).hexdigest() != labels["input"]
        or hashlib.sha256(data).hexdigest() != labels["paired"]
    ):
        raise ValueError("wrong pair ordering")
    result = {
        name: {kind: Counter() for kind in labels["labels"].values()}
        for name in ("original", "preserve")
    }
    pair = Counter()
    for (key, quote, left, right), judgments, source in zip(
        json.loads(data), labels["paired_labels"], json.loads(base), strict=True
    ):
        if source != [key, quote]:
            raise ValueError("source differs")
        arms = list(zip([left, right], judgments, strict=True))
        if flipped(key):
            arms.reverse()
        pair[arms[0][1] + arms[1][1]] += 1
        for arm, (claim, label) in zip(result, arms, strict=True):
            counter = result[arm][labels["labels"][label]]
            counter["total"] += 1
            if label == "X":
                continue
            counter["verbatim"] += int(comparable(claim) == comparable(quote))
            counter["shorter"] += int(len(comparable(claim)) < len(comparable(quote)))
            flags = row_flags([quote], claim, model.score([quote], claim))
            for k in ("legacy", "default", "enhanced", "unscored"):
                counter[k] += flags[k]
    return {"arms": result, "pairs": pair}


def verify(result):
    labels = json.loads(LABELS.read_text())
    pairs = result["pairs"]
    assert sum(pairs.values()) == len(labels["paired_labels"]) == 40
    assert Counter("".join(labels["paired_labels"])) == sum(
        (Counter({k: n}) + Counter({b: n}) for (k, b), n in pairs.items()), Counter()
    )
    for i, arm in enumerate(("original", "preserve")):
        counts = result["arms"][arm]
        for label, kind in labels["labels"].items():
            c = counts[kind]
            n = sum(n for key, n in pairs.items() if key[i] == label)
            assert c.get("total", 0) == n
            assert all(0 <= v <= n for v in c.values())
            if n and label != "X":
                assert c["legacy"] <= c["default"] <= c["enhanced"]
                assert c["verbatim"] + c["shorter"] <= n


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    results = calculate() if args.write else json.loads(OUT.read_text())
    verify(results)
    if args.write:
        OUT.write_text(json.dumps(results, sort_keys=True, indent=2) + "\n")
    print(json.dumps(results))
