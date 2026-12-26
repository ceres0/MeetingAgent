"""Measure disclosure coverage offline. This sink has no HTTP transport or credentials.

Counts in the output refer to first-pass payload rows. Reconciliation requests
repeat selected rows and are verified independently, without double-counting.
"""

import argparse
import re
from collections import Counter
from pathlib import Path

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from scripts.public_eval.bootstrap import history
from scripts.public_eval.mrda import dataset
from scripts.public_eval.score import build, fingerprint
from scripts.public_eval.series import records as series
from scripts.public_eval.sources import records
from scripts.public_eval.speech_review import source
from scripts.public_eval.summarize import write

LINK = re.compile(r"(?i)https?://|www\.")
MAIL = re.compile(r"(?i)[a-z0-9.+_-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}")
MOBILE = re.compile(r"(?<!\d)1[3-9]\d(?:[ -]?\d){8}(?!\d)")
ALIAS = re.compile("〔成员[A-Z]+〕")


class Offline:
    """Collect provider inputs in process. No network callbacks exist."""

    available = True
    provider = "Offline"
    endpoint = "none"
    models = ["sink"]

    def __init__(self):
        self.inputs = []

    def complete(self, _model, _instruction, data, _limit):
        self.inputs.append(data)
        return {
            "summary": [{"text": "Local check only", "refs": [data["turns"][0][0]]}],
            "actions": [],
            "decisions": [],
            "changes": [],
            "questions": [],
            "risks": [],
            "proposals": [],
        }, 1


def all_inputs():
    seen = set()
    for domain, details in history().items():
        if domain in {"bank", "scenario"}:
            continue
        for split in details["partitions"]:
            for r in records(domain, split):
                if r.uid in seen:
                    raise ValueError("duplicate public meeting")
                seen.add(r.uid)
                yield domain, r
    for split in ("train", "dev", "test"):
        for r in series(split):
            if r.uid in seen:
                continue
            seen.add(r.uid)
            yield "debian", r
    yield from (("academic", r) for r in dataset("external"))
    yield from (("opendev", r) for r in source())


def check(doc, safe):
    offline = Offline()
    req = ToolRequest(
        tool="minutes",
        model="sink",
        source_revision=doc["source_revision"],
        base_revision=0,
        mask_sensitive=safe,
    )
    plan = prepare(doc, req, offline, "evaluation")
    generate(offline, doc, req, plan, lambda _: None)
    assert len(offline.inputs) == plan.preview["max_requests"]
    displayed = plan.preview["disclosure"]["turns"]
    expected = {r[0]: r for r in displayed}
    assert displayed == [item for i in offline.inputs[: len(plan.windows)] for item in i["turns"]]
    assert all(expected[item[0]] == item for call in offline.inputs for item in call["turns"])
    speaker_fields = remaining = 0
    for row, orig in zip(displayed, doc["turns"], strict=True):
        if orig["speaker"]:
            speaker_fields += 1
            remaining += int(row[1] == orig["speaker"])
            if safe:
                assert ALIAS.fullmatch(row[1])
    raw = "\n".join(item[2] for item in displayed)
    return {
        "rows": len(displayed),
        "speaker_fields": speaker_fields,
        "original_speaker_fields": remaining,
        "link_patterns": len(LINK.findall(raw)),
        "email_patterns": len(MAIL.findall(raw)),
        "mobile_patterns": len(MOBILE.findall(raw)),
        "sink_calls": len(offline.inputs),
        "reconciliation": int(len(plan.windows) > 1),
    }


def aggregate():
    stats = {}
    for domain, record in all_inputs():
        doc, _ = build(record)
        dest = stats.setdefault(domain, Counter())
        dest.update(records=1)
        try:
            before = check(doc, False)
            after = check(doc, True)
        except AgentError as exc:
            dest[exc.code] += 1
            continue
        dest.update(paired=1)
        for k in before:
            dest["before_" + k] += before[k]
            dest["after_" + k] += after[k]
    combined = Counter()
    for row in stats.values():
        combined.update(row)
    return {
        "code": fingerprint(),
        "mode": "local_capture_only",
        "by_domain": stats,
        "total": combined,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    summary = aggregate()
    print(summary["total"])
    write(args.out, summary)
