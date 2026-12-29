"""Post-hoc audit of rejected numeric replies. Never recover or publish generated wording."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

from meeting_agent.storage import Store
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.intelligence import ApprovedTool, ToolRequest, prepare
from meeting_agent.studio.jobs import SCHEMA, StudioJobs
from meeting_agent.studio.source_receipt import VALUE_ERRORS
from scripts.public_eval import witness_ledger as ledger
from scripts.public_eval import witness_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_report import DELIVERY, REPORT

OUT = PUBLIC / "witness-numbers.json"


def capture_one(queue, index, record):
    req = record["payload"]
    turns = [dict(id=i, speaker=s, text=t) for i, s, t in req["turns"]]
    doc = dict(
        meeting_id="sample",
        title="复核",
        source_revision=sha(canonical(turns)),
        revision=0,
        content_revision=0,
        meeting_date=None,
        meeting_timezone=None,
        turns=turns,
    )
    gateway = Recorded(record)
    queue.gateway = gateway
    arg = ToolRequest(
        tool="ask",
        model="recorded",
        question=req["question"],
        mask_sensitive=False,
        base_revision=0,
        source_revision=doc["source_revision"],
    )
    preview = prepare(doc, arg, gateway, "replay").preview
    task = ApprovedTool(
        **arg.model_dump(),
        allow_cloud=True,
        preview_hash=preview["preview_hash"],
        request_key=str(index),
    )
    job = queue.start("replay", doc, task)
    limit = monotonic() + 10
    while job["status"] in ("queued", "running"):
        require(monotonic() < limit, "job timeout")
        sleep(0.01)
        job = queue.get("replay", job["job_id"])
    require(
        job["status"] == "failed" and job["error"] in VALUE_ERRORS and "result" not in job,
        "wrong refusal",
    )
    items = json.loads(record["raw"])["items"]
    cited = {k for r in items for k in r["refs"]}
    expected = [r["id"] for r in turns if r["id"] in cited]
    require(expected == job["review_refs"] and set(expected) == cited, "wrong navigation")
    require(queue.start("replay", doc, task) == job and gateway.calls == 1, "retry")
    with queue.store._connection() as conn:
        result = conn.execute(
            "select result from studio_jobs where job_id=?", (job["job_id"],)
        ).fetchone()["result"]
        require(json.loads(result) == {"review_refs": expected}, "stored generated content")
    single = []
    for r in items:
        try:
            check_values([r], {t["id"]: t for t in turns})
            single.append("pass")
        except AgentError as exc:
            require(exc.code in VALUE_ERRORS, "different validation")
            single.append(exc.code)
    return [index, job["error"], single, [int(x[1:]) for x in expected]]


def capture(rows):
    pack = load(wire.HOME / "cross-pack.json")
    require(sha(canonical(pack)) == load(wire.GRADE)["pack"], "wrong pack")
    data = []
    with tempfile.TemporaryDirectory() as temp:
        store = Store(Path(temp) / "business.db")
        try:
            with store._connection(write=True) as db:
                db.executescript(SCHEMA)
            q = StudioJobs(store, None)
            try:
                for i, (r, v) in enumerate(zip(rows, pack["rows"], strict=True)):
                    if r["release"] in VALUE_ERRORS:
                        data.append(capture_one(q, i, v))
            finally:
                q.close()
        finally:
            store.close()
    return data


def count(rows, log):
    expected = [i for i, r in enumerate(rows) if r["release"] in VALUE_ERRORS]
    require([e[0] for e in log] == expected, "not all refused answers")
    freq = Counter()
    for i, error, state, refs in log:
        reply = rows[i]
        parts = reply["statements"]
        require(
            error == reply["release"]
            and next((v for v in state if v != "pass"), None) == error
            and refs == sorted({k for p in parts for k in p["refs"]}),
            "wrong source or refusal",
        )
        for v, r in zip(state, parts, strict=True):
            require(v == "pass" or v in VALUE_ERRORS, "unknown signal")
            freq[r["label"] + (".numeric_ok" if v == "pass" else ".numeric_failure")] += 1
    return {
        "refusals": len(log),
        "by_statement": dict(freq),
        "source_count": sum(len(e[-1]) for e in log),
        "accepted": 0,
        "additional_generations": 0,
        "cases": log,
        "delivery": sha(DELIVERY.read_bytes()),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    rows = ledger.results(load(REPORT)["release"])[0]
    data = count(rows, capture(rows) if a.capture else load(OUT)["cases"])
    if a.capture:
        save(OUT, data)
    require(load(OUT) == data, "different queue diagnosis")
    print({k: v for k, v in data.items() if k != "cases"})
