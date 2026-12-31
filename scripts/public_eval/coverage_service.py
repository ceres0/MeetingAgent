"""Replay actual eligible first responses and same-budget offline ablations."""

import json
from dataclasses import dataclass

from meeting_agent.studio import evidence_windows as window
from meeting_agent.studio.gateway import AgentError
from scripts.public_eval import coverage_wire as wire
from scripts.public_eval.bullet_service import INVALID, actions
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded

MODES = ("legacy", "direct", "hierarchy", "fixed", "context")


@dataclass
class Trial:
    source: list
    arm: str
    stream: dict

    def projected(self, method):
        (system, data), plan = wire.actual(self.source, self.arm)
        turns = plan.windows[0]
        raw = self.stream["text"]
        try:
            parsed = {} if method == "fixed" else json.loads(raw)
            result = (
                wire.legacy.project(parsed, turns)
                if method == "legacy"
                else window.select(parsed, turns, data["question"], method=method)
            )
        except (ValueError, AgentError):
            result = None
        if method not in ("legacy", "context"):
            require(method in MODES, "mode")
            raw = canonical(result).decode()
            data = dict(data, turns=turns)
            system = wire.base.POLICY + wire.base.QUESTION + system[len(wire.sentences.PROMPT) :]
        example = dict(payload=data, raw=raw, permitted_systems=[sha(system.encode())])
        return example, result, plan

    def play(self, method, shipping=False):
        example, result, _ = self.projected(method)
        engine = {"legacy": wire.legacy, "context": window}.get(method, wire.base)
        if shipping:
            from meeting_agent.studio import generation_mode as engine
        stub = Recorded(example)
        doc, req = wire.config(self.source)
        plan = engine.prepare(doc, req, stub, "probe")
        require(
            plan.preview["max_requests"] == 1
            and plan.preview["disclosure"]["turns"] == example["payload"]["turns"],
            "preview drift",
        )
        try:
            reply = engine.generate(stub, doc, req, plan, lambda _: None)
        except AgentError as exc:
            require(stub.calls == 1 and exc.code in INVALID, "unknown failure")
            return exc.code, [1] * len((result or {}).get("items", []))
        require(
            stub.calls == reply["requests"] == 1
            and result is not None
            and not reply["claim_checks"]["attempts"]
            and not reply["claim_checks"]["failed"],
            "cost",
        )
        plan.masker.restore(result, "ask", {t["id"]: t for t in plan.turns})
        return "ok" if result["items"] else "empty", actions(result["items"], reply)


def trials(dev=None):
    samples = wire.rows(dev is not None)
    costs = {}
    runs = {m: [] for m in MODES}
    for size in wire.SIZES:
        for arm in wire.ARMS:
            folder = (
                wire.dest(False)
                if dev is None
                else (
                    wire.prior.src.HOME / "browser-masked"
                    if arm == "legacy"
                    else wire.source.HOME / dev
                )
            )
            name = "slots" if arm == "legacy" and dev else arm
            path = folder / f"cross-{size}-{name}.json"
            rows = load(path)
            blocks = [
                load(folder / f"{path.stem}-{i}.json")
                for i in range(0, len(rows), wire.prior.wire.BATCH)
            ]
            require(rows == [r for block in blocks for r in block["rows"]], "changed batches")
            costs[size + "-" + arm] = dict(
                input=sum(r["input"] for r in rows),
                output=sum(r["output"] for r in rows),
                ms=round(sum(b["ms"] for b in blocks)),
                sha=sha(path.read_bytes()),
            )
            for row, answer in zip(samples, rows, strict=True):
                require(
                    answer["key"] == row[0]
                    and answer["stream"] == sha(canonical(answer["tokens"]))
                    and len(answer["tokens"]) == answer["output"] <= 420,
                    "first answer drift",
                )
                for mode in MODES:
                    if (mode == "legacy") == (arm == "legacy"):
                        runs[mode].append(Trial(row, arm, answer))
    return runs, costs
