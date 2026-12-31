"""Paired one-pass first responses. The privacy option is on in both arms."""

import argparse
from types import SimpleNamespace
from unittest.mock import patch

from meeting_agent.studio import evidence_generation as legacy
from meeting_agent.studio import evidence_index as sentences
from meeting_agent.studio import intelligence as base
from scripts.public_eval import coverage_sources as source
from scripts.public_eval import panelists_generation as prior
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.turns_generate import capture

LOCK = PUBLIC / "coverage-freeze.json"
ARMS = ("legacy", "index")
SIZES = prior.wire.SIZES


def check():
    spec = load(LOCK)
    for name, expected in spec["files"].items():
        path = (prior.wire.ROOT / name).resolve()
        require(path.is_relative_to(prior.wire.ROOT) and sha(path.read_bytes()) == expected, name)
    return spec


def rows(dev=False):
    if dev:
        return prior.rows()
    check()
    require(sha(source.DATA.read_bytes()) == load(source.SAMPLE)["material"], "roster")
    return load(source.DATA)


def config(row):
    data = prior.payload(row)
    doc = dict(
        meeting_id="probe",
        title="单次会议",
        source_revision="0" * 64,
        revision=0,
        content_revision=0,
        meeting_date=None,
        meeting_timezone=None,
        turns=[dict(id=i, speaker=s, text=v, part=0) for i, s, v in data["turns"]],
    )
    req = base.ToolRequest(
        tool="ask",
        model="recorded",
        question=data["question"],
        source_revision=doc["source_revision"],
        base_revision=0,
        mask_sensitive=True,
    )
    return doc, req


def actual(row, arm):
    class Capture(Recorded):
        def complete(self, model, system, payload, limit):
            self.out = (system, payload)
            return {"items": []}, 0

    stub = Capture({})
    doc, req = config(row)
    plan = legacy.prepare(doc, req, stub, "probe")
    reply = legacy.generate(stub, doc, req, plan, lambda _: None)
    require(reply["requests"] == 1 and reply["mask_sensitive"], "wire")
    system, data = stub.out
    if arm == "index":
        prefix = base.POLICY + legacy.CARDS
        require(system.startswith(prefix), "mismatch")
        index, wire = sentences.build(data["turns"])
        require(index, "no eligible evidence")
        system = sentences.PROMPT + system[len(prefix) :]
        data = dict(data, turns=wire)
    return (system, data), plan


def dest(dev):
    return source.HOME / ("schema" if dev else "blind")


def record(size, arm, dev):
    samples = rows(dev)
    packets = {r[0]: actual(r, arm)[0] for r in samples}
    systems = {sys for sys, _ in packets.values()}
    require(len(systems) == 1 and len(packets) == len(samples), "system or order")
    folder = dest(dev)
    folder.mkdir(exist_ok=True)
    wire = prior.wire
    runner = SimpleNamespace(
        BATCH=wire.BATCH,
        SIZES=SIZES,
        ARMS=("prior",),
        HOME=folder,
        source=lambda _: samples,
        encode=wire.encode,
        question=prior.src.question,
        applies=legacy.applies,
        payload=lambda row: packets[row[0]][1],
        dest_name=lambda *_: arm,
    )
    with patch.object(wire, "instruction", lambda _: next(iter(systems))):
        capture(runner, size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("size", choices=SIZES)
    parser.add_argument("arm", choices=ARMS)
    parser.add_argument("--dev", action="store_true")
    args = parser.parse_args()
    record(args.size, args.arm, args.dev)
