"""Review and save explicitly chosen meetings from one text collection."""

import json
from datetime import date

from pydantic import Field, StrictInt, model_validator

from meeting_agent.schemas import ExactText, StrictModel
from meeting_agent.storage import Conflict, _hash, _json
from meeting_agent.studio.library import ingest
from meeting_agent.studio.series import MAX_SESSIONS, sections
from meeting_agent.studio.sources import ImportRequest, Intake, SourceError, SourcePart

SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_collection_receipts(
  workspace_id TEXT NOT NULL, request_key TEXT NOT NULL, input_hash TEXT NOT NULL,
  result TEXT NOT NULL, PRIMARY KEY(workspace_id, request_key)
);
"""


class Collection(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    content: ExactText = Field(min_length=1, max_length=500000)
    cuts: list[StrictInt] | None = Field(default=None, max_length=MAX_SESSIONS - 1)

    @model_validator(mode="after")
    def size(self):
        if len(self.content.encode("utf-8")) > 800000:
            raise ValueError("collection_size")
        return self


class Pick(StrictModel):
    first: StrictInt = Field(ge=1, le=40000)
    title: str = Field(min_length=1, max_length=200)
    meeting_date: date | None


class Selection(Collection):
    picks: list[Pick] = Field(min_length=1, max_length=MAX_SESSIONS)
    project_id: str | None = Field(default=None, max_length=128, min_length=1)
    meeting_timezone: str | None = Field(default=None, max_length=100, min_length=1)


class SaveSelection(Selection):
    idempotency_key: str = Field(min_length=1, max_length=128)
    preview_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


def inspect_collection(payload):
    return sections(payload.content, payload.cuts)


def selected(payload):
    plan = inspect_collection(payload)
    lines = payload.content.splitlines(keepends=True)
    choices = {item.first: item for item in payload.picks}
    valid = [m["first"] for m in plan["sessions"] if m["first"] in choices]
    if valid != [item.first for item in payload.picks]:
        raise SourceError("collection_choices")
    for i, m in enumerate(plan["sessions"], 1):
        first, last = m["first"], m["last"]
        if first not in choices:
            continue
        choice = choices[first]
        part = SourcePart(
            name=f"{payload.name[:165]} · 原文件第 {first}–{last} 行",
            format="text",
            content="".join(lines[first - 1 : last]),
        )
        yield (
            i,
            m,
            Intake(
                parts=[part],
                title=choice.title,
                meeting_date=choice.meeting_date,
                meeting_timezone=payload.meeting_timezone,
                project_id=payload.project_id,
            ),
        )


def prepare(store, scope, payload):
    jobs = []
    for index, m, row in selected(payload):
        try:
            result = ingest(store, scope, row)
        except SourceError as exc:
            raise SourceError(exc.code, index, exc.cue) from None
        jobs.append((m, row, result))
    checksum = _hash(
        {
            "version": 1,
            "workspace": scope,
            "packet": payload.model_dump(mode="json", exclude={"preview_hash", "idempotency_key"}),
            "entries": [r["preview_hash"] for m, p, r in jobs],
        }
    )
    return checksum, jobs


def preview_collection(store, scope, payload):
    checksum, jobs = prepare(store, scope, payload)
    return {
        "preview_hash": checksum,
        "meetings": [
            {
                "first": m["first"],
                "last": m["last"],
                "flags": m["flags"],
                **{
                    k: r[k]
                    for k in (
                        "title",
                        "meeting_date",
                        "char_count",
                        "segment_count",
                        "duplicate_id",
                    )
                },
            }
            for m, _, r in jobs
        ],
    }


def save_collection(store, scope, payload):
    key = _hash(["collection", payload.idempotency_key])
    digest = _hash(payload.model_dump(mode="json"))
    # The existing intake code borrows this connection for all per-meeting
    # writes, project links and replay receipts. No partially saved batch.
    with store.atomic() as db:
        prior = db.execute(
            "SELECT input_hash,result FROM studio_collection_receipts WHERE workspace_id=? AND request_key=?",
            (scope, key),
        ).fetchone()
        if prior:
            if prior["input_hash"] != digest:
                raise Conflict("batch key reused", "import_conflict")
            return {"meetings": json.loads(prior["result"]), "replayed": True}
        checksum, jobs = prepare(store, scope, payload)
        if checksum != payload.preview_hash:
            raise Conflict("batch preview changed", "stale_preview")
        meetings = []
        for m, row, result in jobs:
            item = ImportRequest(
                **row.model_dump(),
                preview_hash=result["preview_hash"],
                idempotency_key="series-" + _hash([key, m["first"]]),
            )
            meetings.append({"first": m["first"], **ingest(store, scope, item)})
        db.execute(
            "INSERT INTO studio_collection_receipts VALUES(?,?,?,?)",
            (scope, key, digest, _json(meetings)),
        )
        return {"meetings": meetings, "replayed": False}
