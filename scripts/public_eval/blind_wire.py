"""Replay the recorded model JSON through Studio's actual one-turn path offline."""

import argparse
import json
from collections import Counter

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from scripts.public_eval.blind_eval import Replay
from scripts.public_eval.blind_model import ASK, POLICY, QUESTION
from scripts.public_eval.blind_read import STAGES, decode, labeled
from scripts.public_eval.blind_sources import WORK, load
from scripts.public_eval.pair_prompt import CONDENSE


class Recorded:
    available = True
    provider = "replay"
    endpoint = "local"
    models = ["recorded"]

    def __init__(self, source, raw, compact):
        self.source, self.raw = source, raw
        self.expected = POLICY + QUESTION + (CONDENSE if compact else "")

    def complete(self, model, system, payload, tokens):
        if self.expected != system:
            raise ValueError("changed instruction at the product boundary")
        if payload["turns"] != [["t1", None, self.source]] or payload["question"] != ASK:
            raise ValueError("different input or extra turn")
        try:
            blob = json.loads(self.raw)
        except ValueError:
            raise AgentError("invalid_response") from None
        if not isinstance(blob, dict):
            raise AgentError("invalid_response")
        return blob, None


def replay(src, raw, net=None, *, compact=False, strict=False, observe=None):
    service = Recorded(src, raw, compact)
    doc = {
        "meeting_id": "probe",
        "title": "meeting",
        "content_revision": 0,
        "revision": 0,
        "source_revision": "0" * 64,
        "meeting_date": None,
        "meeting_timezone": None,
        "turns": [{"id": "t1", "text": src, "speaker": None}],
    }
    p = ToolRequest(
        tool="ask",
        question=ASK,
        model="recorded",
        base_revision=0,
        source_revision=doc["source_revision"],
        mask_sensitive=False,
        **({"condense": True} if compact else {}),
        **({"strict_evidence": True} if strict else {}),
    )
    plan = prepare(doc, p, service, "probe", net)
    try:
        value = generate(service, doc, p, plan, lambda _: None, net)
    except AgentError as exc:
        return str(exc), False
    if observe:
        observe(value)
    if value.get("withheld"):
        return value["withheld"][0]["issue"], False
    if not value["items"]:
        return "empty", False
    if len(value["items"]) != 1:
        return "multiple", False
    m = value["claim_checks"]
    return "pass", bool(m.get("long_uncertain") or m.get("weak_match"))


def check(stage, tag):
    expected = load(WORK / f"{stage}-results-{tag}.json")
    answers = {
        k: {x["key"]: x["text"] for x in load(WORK / f"{stage}-{k}.json")}
        for k in ["small", "large"]
    }
    stats = Counter()
    int8 = load(WORK / f"{stage}-int8.json")["rows"]
    for row, (_, _, key, src, model, status, claim, label) in zip(
        expected, labeled(stage), strict=True
    ):
        if row["model"] != model or row["key"] != key:
            raise ValueError("wrong sample")
        actual = answers[model][key]
        if status != decode(actual)[0]:
            raise ValueError("wrong response")
        for mode in ["rules", "int8"]:
            verify = (
                Replay(src, claim, int8[key + model][0])
                if mode == "int8" and status == "ok"
                else None
            )
            code, soft = replay(src, actual, verify)
            stats[mode + "_replays"] += 1
            if label != "X" and row[mode] != code:
                raise ValueError((stage, row["index"], mode, code, row[mode]))
            if label == "X":
                stats["not_scored_" + mode + "_" + code] += 1
            elif soft:
                stats["advisory_" + mode + "_" + label] += 1
    return dict(stats)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("arm", choices=["baseline", "candidate", "release"])
    args = p.parse_args()
    for stage in STAGES:
        tag = args.arm
        if tag == "release":
            tag = "candidate" if stage in {"pilot", "transfer"} else "final"
        result = check(stage, tag)
        print(args.arm, stage, result, flush=True)
        (WORK / f"{stage}-wire-{args.arm}.json").write_text(json.dumps(result))
