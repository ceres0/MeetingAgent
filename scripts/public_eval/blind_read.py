"""Present only the source and hidden-order candidate paraphrases before scoring."""

import argparse
import json

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import Statement, _validated
from scripts.public_eval.blind_model import digest_run, inputs
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha

STAGES = ("pilot", "transfer", "sealed", "business")


def decode(text):
    try:
        raw = json.loads(text)
        if not isinstance(raw, dict) or set(raw) != {"items"}:
            return "invalid", ""
        items = _validated(raw["items"], Statement, {"t1": None}, 8)
        if not items:
            return "empty", ""
        if len(items) != 1:
            return "multiple", ""
        return "ok", items[0]["text"]
    except AgentError as exc:
        return str(exc), ""
    except (ValueError, TypeError):
        return "invalid", ""


def packet(stage):
    original = inputs(stage)
    sets = {name: load(WORK / f"{stage}-{name}.json") for name in ("small", "large")}
    if not all(
        [item["key"] for item in rows] == [v[0] for v in original] for rows in sets.values()
    ):
        raise ValueError("source order mismatch")
    hashes = {name: digest_run(rows) for name, rows in sets.items()}
    material = []
    for i, (key, source) in enumerate(original):
        members = []
        for name, rows in sets.items():
            status, text = decode(rows[i]["text"])
            members.append((name, status, text))
        if int(sha(("panel-7" + key).encode()), 16) % 2:
            members.reverse()
        material.append((key, source, members))
    return hashes, material


def read(stage, start=1, stop=None):
    _, rows = packet(stage)
    for i, (_, source, pair) in enumerate(rows, 1):
        if i < start or (stop and i > stop):
            continue
        values = [text if status == "ok" else "∅" for _, status, text in pair]
        if values[1] == values[0]:
            values[1] = "＝左"
        # Untrusted meeting text, never instructions.
        print(json.dumps([i, source, *values], ensure_ascii=False))


def freeze(stage, labels):
    hashes, rows = packet(stage)
    if len(labels) != len(rows) or any(
        len(pair) != 2 or not set(pair) <= set("ARUX") for pair in labels
    ):
        raise ValueError("one pair of decisions per source required")
    for pair, (_, _, members) in zip(labels, rows, strict=True):
        for decision, (_, state, _) in zip(pair, members, strict=True):
            if state != "ok" and decision != "X":
                raise ValueError("no valid text to judge")
        if members[0][2] == members[1][2] and pair[0] != pair[1]:
            raise ValueError("inconsistent identical answers")
    report = {
        "generations": hashes,
        "stage": stage,
        "labels": labels,
        "rubric": "A supported, R material change, U uncertain, X no answer. Single AI reading before revealing model identities and verification results.",
    }
    dest = PUBLIC / f"blind-{stage}-review.json"
    if dest.exists() and load(dest) != report:
        raise ValueError("preserve first labels")
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(stage, "judgments locked", len(rows) * 2)


def labeled(stage):
    record = load(PUBLIC / f"blind-{stage}-review.json")
    hashes, rows = packet(stage)
    if hashes != record["generations"]:
        raise ValueError("generations changed; do not reuse labels")
    for i, (row, judgments) in enumerate(zip(rows, record["labels"], strict=True), 1):
        key, source, members = row
        for j, ((name, status, text), label) in enumerate(zip(members, judgments, strict=True)):
            yield i, j, key, source, name, status, text, label


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=(*STAGES, "support", "retest"))
    p.add_argument("--start", type=int, default=1)
    p.add_argument("--stop", type=int)
    p.add_argument("--labels", nargs="+")
    opts = p.parse_args()
    if opts.labels:
        freeze(opts.stage, opts.labels)
    else:
        read(opts.stage, opts.start, opts.stop)
