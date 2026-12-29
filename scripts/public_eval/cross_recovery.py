"""Replay the 24 format exclusions through the real queue without sending a request."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

from meeting_agent.storage import Store
from meeting_agent.studio.intelligence import ApprovedTool, ToolRequest, prepare
from meeting_agent.studio.jobs import SCHEMA, StudioJobs
from meeting_agent.studio.source_receipt import CODE
from scripts.public_eval.cross_wire import GRADE, HOME
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.semantic_runner import save

REPORT = PUBLIC / "cross-recovery.json"


def recover(queue, request, i):
    wire = request["payload"]
    turns = [dict(id=n, speaker=s, text=t) for n, s, t in wire["turns"]]
    doc = dict(
        meeting_id="sample",
        title="回看",
        source_revision=sha(canonical(turns)),
        revision=0,
        content_revision=0,
        meeting_date=None,
        meeting_timezone=None,
        turns=turns,
    )
    model = Recorded(request)
    queue.gateway = model
    req = ToolRequest(
        tool="ask",
        model="recorded",
        question=wire["question"],
        mask_sensitive=False,
        base_revision=0,
        source_revision=doc["source_revision"],
    )
    plan = prepare(doc, req, model, "replay")
    approved = ApprovedTool(
        **req.model_dump(),
        preview_hash=plan.preview["preview_hash"],
        allow_cloud=True,
        request_key=str(i),
    )
    job = queue.start("replay", doc, approved)
    limit = monotonic() + 8
    while job["status"] in ("queued", "running"):
        require(monotonic() < limit, "local receipt timeout")
        sleep(0.005)
        job = queue.get("replay", job["job_id"])
    item = json.loads(request["raw"])["items"][0]
    require(
        job["status"] == "failed" and job["error"] == CODE and "result" not in job,
        "answer not rejected",
    )
    require(item["text"] not in str(job) and model.calls == 1, "generated wording or second call")
    ordered = [t["id"] for t in turns if t["id"] in item["refs"]]
    require(job["review_refs"] == ordered and len(ordered) == len(item["refs"]), "partial recovery")
    require(
        queue.start("replay", doc, approved) == job and model.calls == 1,
        "explicit retry changed job",
    )
    return len(ordered)


def capture():
    batch = load(HOME / "cross-pack.json")
    ledger = load(GRADE)
    require(sha(canonical(batch)) == ledger["pack"], "changed first answers")
    lengths = Counter()
    with tempfile.TemporaryDirectory() as root:
        store = Store(Path(root) / "business.db")
        try:
            with store._connection(write=True) as db:
                db.executescript(SCHEMA)
            queue = StudioJobs(store, None)
            try:
                for i, (item, (tag, _, _)) in enumerate(
                    zip(batch["rows"], ledger["grades"], strict=True)
                ):
                    if tag == "X":
                        lengths[str(recover(queue, item, i))] += 1
            finally:
                queue.close()
        finally:
            store.close()
    save(
        REPORT,
        {
            "pack": ledger["pack"],
            "counts": dict(lengths),
            "failed": sum(lengths.values()),
            "answers": 0,
            "extra_requests": 0,
        },
    )


def verify():
    r, ledger = load(REPORT), load(GRADE)
    total = sum(tag[0] == "X" for tag in ledger["grades"])
    require(
        r["pack"] == ledger["pack"]
        and total == r["failed"] == sum(r["counts"].values())
        and set(r["counts"]) <= set("678")
        and r["answers"] == r["extra_requests"] == 0,
        "wrong recovery flow",
    )
    return r


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        capture()
    print(verify())
