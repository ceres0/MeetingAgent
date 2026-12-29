"""Exercise the failed-request UI contract on archived first outputs, without saving their words."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

from meeting_agent import __version__
from meeting_agent.storage import Store
from meeting_agent.studio.intelligence import ApprovedTool, ToolRequest, prepare
from meeting_agent.studio.jobs import SCHEMA, StudioJobs
from meeting_agent.studio.source_receipt import CODE, VALUE_ERRORS
from scripts.public_eval import clause_ledger as ledger
from scripts.public_eval import clause_report, clause_wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "clause-failures.json"


def once(queue, i, row):
    req = row["payload"]
    turns = [dict(id=k, speaker=s, text=t) for k, s, t in req["turns"]]
    doc = dict(
        meeting_id="sample",
        title="离线回放",
        source_revision=sha(canonical(turns)),
        revision=0,
        content_revision=0,
        meeting_date=None,
        meeting_timezone=None,
        turns=turns,
    )
    replay = Recorded(row)
    queue.gateway = replay
    payload = ToolRequest(
        tool="ask",
        model="recorded",
        question=req["question"],
        mask_sensitive=False,
        base_revision=0,
        source_revision=doc["source_revision"],
    )
    ticket = prepare(doc, payload, replay, "sample").preview
    task = ApprovedTool(
        **payload.model_dump(),
        allow_cloud=True,
        preview_hash=ticket["preview_hash"],
        request_key=str(i),
    )
    job = queue.start("sample", doc, task)
    end = monotonic() + 30
    while job["status"] in ("running", "queued"):
        require(monotonic() < end, "stuck request")
        sleep(0.01)
        job = queue.get("sample", job["job_id"])
    require(
        job["status"] == "failed"
        and "result" not in job
        and job["part"] == 1
        and queue.start("sample", doc, task) == job
        and replay.calls == 1,
        "unexpected success or retry",
    )
    with queue.store._connection() as db:
        result = db.execute(
            "SELECT result FROM studio_jobs WHERE job_id=?", (job["job_id"],)
        ).fetchone()["result"]
    refs = job.get("review_refs", [])
    require(
        (not refs and result is None) or (refs and json.loads(result) == {"review_refs": refs}),
        "stored wording",
    )
    try:
        obj = json.loads(row["raw"])
    except ValueError:
        require(not refs, "fabricated sources")
        reason = "json"
    else:
        keys = {k for item in obj["items"] for k in item["refs"]}
        require(
            refs == [v["id"] for v in turns if v["id"] in keys] and set(refs) == keys,
            "unreviewed references",
        )
        reason = "numbers" if job["error"] in VALUE_ERRORS else "citations"
        if reason == "citations":
            require(
                len(obj["items"]) == 1
                and 5 < len(obj["items"][0]["refs"]) <= 8
                and job["error"] == CODE,
                "new failure group needs separate review",
            )
    return [i, reason, job["error"], [int(k[1:]) for k in refs]]


def capture(answers):
    require(__version__ == load(clause_report.DELIVERY)["version"], "use actual delivery")
    pack = load(clause_wire.PACK)
    require(sha(canonical(pack)) == load(clause_wire.GRADE)["pack"], "different prompts")
    with tempfile.TemporaryDirectory() as name:
        database = Store(Path(name) / "business.db")
        try:
            with database._connection(write=True) as db:
                db.executescript(SCHEMA)
            queue = StudioJobs(database, None)
            try:
                return [
                    once(queue, i, entry)
                    for i, (answer, entry) in enumerate(zip(answers, pack["rows"], strict=True))
                    if answer["delivery"] not in ("ok", "partial")
                ]
            finally:
                queue.close()
        finally:
            database.close()


def count(answers, traces):
    failures = [i for i, v in enumerate(answers) if v["delivery"] not in ("ok", "partial")]
    require(failures == [r[0] for r in traces], "missing failed reply")
    counts = Counter()
    by_model = Counter()
    by_kind = Counter()
    for index, stage, error, refs in traces:
        answer = answers[index]
        row = answer["record"]
        if stage == "numbers":
            require(
                answer["delivery"] == error
                and error in VALUE_ERRORS
                and refs == sorted({k for v in answer["statements"] for k in v["refs"]}),
                "wrong value source",
            )
        else:
            require(
                answer["delivery"] == "invalid_response" and row["state"] == "format",
                "not a schema failure",
            )
            if stage == "citations":
                require(6 <= len(refs) <= 8 and error == CODE, "not an over-limit failure")
            else:
                require(
                    stage == "json" and error == "invalid_response" and not refs,
                    "unverified source",
                )
        require(
            all(type(k) is int and 1 <= k <= row["turns"] for k in refs)
            and sorted(set(refs)) == refs,
            "invalid aid",
        )
        counts[stage] += 1
        by_model[row["model"] + "." + stage] += 1
        by_kind[row["source"] + "." + stage] += 1
    return dict(
        cases=traces,
        n=len(traces),
        kinds=dict(counts),
        generators=dict(by_model),
        sources=dict(by_kind),
        navigation=sum(bool(r[3]) for r in traces),
        shown_statements=0,
        additional=0,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    report = load(clause_report.DELIVERY)
    answers = ledger.load_results(report["selected"])[0]
    cases = capture(answers) if a.capture else load(OUT)["cases"]
    value = count(answers, cases) | {"delivery": sha(clause_report.DELIVERY.read_bytes())}
    if a.capture:
        save(OUT, value)
    require(value == load(OUT), "changed failure trace")
    print({k: v for k, v in value.items() if k != "cases"})


if __name__ == "__main__":
    main()
