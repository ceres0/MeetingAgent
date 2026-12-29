"""Run each recorded single-request answer against a real Studio service tree.

The archival checkout is selected by PYTHONPATH. Only the instruction differs
in the counterfactual arms. Model identity and all expected digests are checked.
"""

import argparse
import json
from pathlib import Path
from time import perf_counter_ns

from meeting_agent import __version__
from meeting_agent.studio import intelligence
from meeting_agent.studio.entailment import LocalEntailment
from meeting_agent.studio.gateway import AgentError
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.semantic_runner import save as _save

HOME = PUBLIC.parents[2] / "data/local/exchange-v1"
VERSIONS = {"1.56.0": "base", "1.57.0": "proposal", "1.58.0": "release"}


class Recorded:
    provider = "replay"
    endpoint = "local"
    models = ["recorded"]
    available = True

    def __init__(self, example):
        self.example = example
        self.calls = 0

    def complete(self, model, system, payload, tokens):
        self.calls += 1
        if self.calls != 1 or payload != self.example["payload"] or model != "recorded":
            raise ValueError("input or cost changed")
        self.prompt = sha(system.encode())
        if self.prompt not in self.example["permitted_systems"]:
            raise ValueError("unregistered service prompt")
        try:
            reply = json.loads(self.example["raw"])
        except ValueError:
            raise AgentError("invalid_response") from None
        if not isinstance(reply, dict):
            raise AgentError("invalid_response")
        return reply, None


def run(row, mode="daily", net=None):
    gateway = Recorded(row)
    source = row["payload"]
    turns = [{"id": t, "text": v, "speaker": s} for t, s, v in source["turns"]]
    doc = {
        "meeting_id": "probe",
        "title": "单次会议",
        "source_revision": "0" * 64,
        "revision": 0,
        "content_revision": 0,
        "meeting_date": None,
        "meeting_timezone": None,
        "turns": turns,
    }
    req = intelligence.ToolRequest(
        tool="ask",
        question=source["question"],
        model="recorded",
        source_revision=doc["source_revision"],
        base_revision=0,
        mask_sensitive=False,
        strict_evidence=mode == "strict",
        balanced_evidence=mode == "balanced",
    )
    plan = intelligence.prepare(doc, req, gateway, "probe", net)
    try:
        outcome = intelligence.generate(gateway, doc, req, plan, lambda _: None, net)
    except AgentError as e:
        if gateway.calls != 1:
            raise
        return {"decision": "invalid", "reason": str(e), "prompt": gateway.prompt, "attempts": 0}
    if (
        outcome["requests"] != 1
        or gateway.calls != 1
        or outcome.get("claim_checks", {}).get("failed")
    ):
        raise ValueError("model failure or bad cost")
    decision = "pass"
    reason = ""
    findings = outcome.get("withheld", []) or outcome.get("claim_advice", [])
    if outcome.get("withheld"):
        decision = "stop"
    elif len(outcome["items"]) != 1:
        decision = "invalid"
    elif findings:
        decision = "warn"
    if findings:
        reason = findings[0]["issue"]
    return {
        "decision": decision,
        "reason": reason,
        "prompt": gateway.prompt,
        "attempts": outcome["claim_checks"]["attempts"],
    }


def replay(stage, path):
    batch = load(HOME / f"{stage}-pack.json")
    sig = sha(canonical(batch))
    record = load(
        PUBLIC / "exchange-readings.json" if stage == "test" else HOME / "dev-readings.json"
    )
    if record["generations"] != batch["generations"] or record["input"] != batch["input"]:
        raise ValueError("panel drift")
    model = LocalEntailment(path) if path else None
    version = VERSIONS[__version__]
    output = []
    times = []
    for row in batch["rows"]:
        if row["status"] != "ok":
            output.append({"id": row["id"], "status": row["status"]})
            continue
        t = perf_counter_ns()
        default = run(row)
        times.append((perf_counter_ns() - t) / 1e6)
        summary = {
            "id": row["id"],
            "status": "ok",
            "daily": default,
            "balanced": run(row, "balanced"),
            "strict": run(row, "strict"),
        }
        if model:
            summary["local"] = run(row, net=model)
        output.append(summary)
    fn = HOME / f"{stage}-{version}-wire.json"
    _save(fn, {"input": sig, "version": __version__, "rows": output})
    info = {
        "version": __version__,
        "outputs": sha(fn.read_bytes()),
        "count": len(output),
        "valid": len(times),
        "local_calls": sum(r.get("local", {}).get("attempts", 0) for r in output),
    }
    stats = HOME / f"{stage}-{version}-timing.json"
    if not stats.exists():
        info["p50_ms"] = round(sorted(times)[len(times) // 2], 3)
        info["p95_ms"] = round(sorted(times)[int(len(times) * 0.95)], 3)
        _save(stats, info)
    print(version, load(stats))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("test", "dev"))
    p.add_argument("--nli", type=Path)
    opt = p.parse_args()
    replay(opt.stage, opt.nli)
