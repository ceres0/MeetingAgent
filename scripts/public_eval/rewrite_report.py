"""Run the real one-turn local draft path against unmodified stored 1.7B responses."""

import argparse
import json
from collections import Counter
from types import SimpleNamespace

from meeting_agent.studio.rewrite import RewriteRequest, rewrite
from scripts.public_eval.blind_sources import PUBLIC, load
from scripts.public_eval.pair_generate import BATCHES, digest_answers, records

OUT = PUBLIC / "rewrite-audit.json"


def run(batch):
    review = load(batch.reviews)
    if review["output"] != digest_answers(batch):
        raise ValueError("different generations")
    counts = Counter()
    methods = Counter()
    for labels, (_, _, _, model, source, pair) in zip(
        review["labels"], records(batch), strict=True
    ):
        if model != "small":
            continue
        doc = {
            "content_revision": 0,
            "source_revision": "c" * 64,
            "revision": 0,
            "turns": [{"id": "t7", "text": source}],
        }
        payload = RewriteRequest(ref="t7", base_revision=0, source_revision=doc["source_revision"])
        for label, (arm, packet, _, _) in zip(labels, pair, strict=True):
            if arm != "concise":
                continue

            def answer(text, selected=source, original=packet["reply"]):
                if text != selected:
                    raise ValueError("wrong quote")
                return original

            value = rewrite(doc, payload, SimpleNamespace(complete=answer))
            if not value["read_only"] or value["ref"] != "t7" or value["scanned_turns"] != 1:
                raise ValueError("scope changed")
            if value["state"] == "draft":
                (item,) = value["items"]
                if item["refs"] != ["t7"] or value["draft_size"] * 10 > 9 * value["source_size"]:
                    raise ValueError("bad draft")
            elif value.get("items"):
                raise ValueError("blocked item shown")
            else:
                methods[value["code"]] += 1
            counts["total"] += 1
            counts[value["state"]] += 1
            counts[value["state"] + "_" + label] += 1
    return {
        "input": review["input"],
        "output": review["output"],
        "counts": dict(counts),
        "reason": dict(methods),
    }


def verify(data):
    assert set(data) == set(BATCHES)
    for name, row in data.items():
        batch = BATCHES[name]
        for key in ("input", "output"):
            assert row[key] == load(batch.reviews)[key]
        origin = load(batch.evaluation)["small"]["concise_release"]
        c = row["counts"]
        assert c["total"] == origin["total"] == c["draft"] + c["source_only"]
        assert c["source_only"] == sum(row["reason"].values())
        assert c["draft_A"] == origin["usable"]
        for label in "ARUX":
            assert c.get("draft_" + label, 0) + c.get("source_only_" + label, 0) == origin.get(
                label, 0
            )
        assert c.get("draft_R", 0) <= origin["leaked"] and not c.get("draft_X")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    opts = p.parse_args()
    data = {k: run(v) for k, v in BATCHES.items()} if opts.write else load(OUT)
    verify(data)
    if opts.write:
        OUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print("Checked local accepted answers and all source-only responses.")
