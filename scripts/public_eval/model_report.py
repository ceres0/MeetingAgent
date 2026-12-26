"""Aggregate already finished local QA replays. No credentials or provider calls.

The compared prompts receive the same question/excerpts within each pair. Exact
source labels remain local, so pseudonyms cannot be joined to meeting text here.
"""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from scripts.public_eval.collect import sha
from scripts.public_eval.live_compare import BUDGET, LEDGER, RUNS

PAIRED = (*range(5), *range(8, 13))


def classify(reply, label):
    if "error" in reply:
        return "error"
    if not reply["items"]:
        return "abstain"
    if label is None:
        return "answered_control"
    positions = [
        label["source_positions"][int(ref[1:]) - 1]
        for item in reply["items"]
        for ref in item["refs"]
    ]
    hits = [any(a <= pos <= b for a, b in label["spans"]) for pos in positions]
    if all(hits):
        return "all_in_range"
    if any(hits):
        return "mixed"
    return "outside"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def score(path, arm, nums=range(16)):
    labels = None
    if arm not in {"guard", "offtopic"}:
        labels = load(RUNS / ("old-truth.json" if arm == "old" else "new-truth.json"))
    outcomes = Counter()
    tokens = 0
    counts = 0
    eligible = 0
    seconds = 0
    for i in nums:
        f = path / f"{arm}{i:02}.result.json"
        if not f.exists() and path == RUNS and arm == "old" and i == 12:
            # The first runner terminated on one invalid response. The failure
            # remains in the ledger and was never resubmitted.
            outcomes["error"] += 1
            continue
        item = load(f)
        assert item["case"] == arm + f"{i:02}"
        reply = item["answer"]
        seconds += item["seconds"]
        if reply.get("tokens") is not None:
            tokens += reply["tokens"]
            counts += 1
        outcomes[classify(reply, labels[i] if labels else None)] += 1
    if labels:
        eligible = sum(
            any(
                a <= pos <= b
                for a, b in labels[i]["spans"]
                for pos in labels[i]["source_positions"]
            )
            for i in nums
        )
    return {
        "cases": len(nums),
        "outcomes": dict(outcomes),
        **(
            {"retrieved_any": eligible, "cited_any": outcomes["all_in_range"] + outcomes["mixed"]}
            if labels
            else {}
        ),
        "responses_with_usage": counts,
        "known_tokens": tokens,
        "recorded_seconds": round(seconds, 3),
    }


def aggregate():
    with closing(sqlite3.connect(LEDGER.as_uri() + "?mode=ro", uri=True)) as db:
        ledger = dict(db.execute("SELECT status,count(*) FROM attempts GROUP BY status"))
        known = db.execute("SELECT sum(json_extract(result,'$.tokens')) FROM attempts").fetchone()[
            0
        ]
    if sum(ledger.values()) != 59 or ledger.get("invalid_response") != 1:
        raise ValueError("The recorded run is incomplete. No requests will be issued.")
    old, new, neg, pair = (
        load(RUNS / (k + ".json")) for k in ("redacted-a", "redacted-b", "abstain-a", "grounded")
    )
    assert len(old) == len(new) == 16 and len(neg) == 8 and len(pair) == 18
    assert all(a["question"] == b["question"] for a, b in zip(old, new, strict=True))
    for s, t in zip([new[i] for i in PAIRED] + neg, pair, strict=True):
        assert {**s, "case": t["case"]} == t
    assert load(RUNS / "local-both.json") == new + neg
    local = RUNS.parent / "mlx"

    def controls(path, prefix="offtopic"):
        return score(path, prefix, range(8))

    result = {
        "scope": "reviewed_training_excerpts_only",
        "provider": "MiMo",
        "model": load(RUNS / "new01.result.json")["answer"]["model"],
        "cap": BUDGET,
        "attempts": sum(ledger.values()),
        "ledger": ledger,
        "known_tokens": known,
        "pilot_excluded": 1,
        "redacted_packet_sha256": {
            k: sha(RUNS / (k + ".json"))
            for k in ("redacted-a", "redacted-b", "abstain-a", "grounded")
        },
        "retrieval": {"before": score(RUNS, "old"), "after": score(RUNS, "new")},
        "prompt": {
            "before": score(RUNS, "new", PAIRED),
            "after": score(RUNS, "ground", PAIRED),
            "controls_before": controls(RUNS),
            "controls_after": controls(RUNS, "guard"),
        },
        "mlx_qwen3_1_7b_4bit": {
            "before": score(local / "before", "old"),
            "after": score(local / "after", "new"),
            "controls": controls(local / "control"),
            "prompts": {
                k: {"cases": score(local / k, "new"), "controls": controls(local / k)}
                for k in (
                    "concise",
                    "verbatim",
                    "selective",
                    "direct",
                    "single",
                    "precise",
                    "current",
                )
            },
        },
    }
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    out = aggregate()
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
