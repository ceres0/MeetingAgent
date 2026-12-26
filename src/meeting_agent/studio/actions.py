"""Review a task snapshot, then publish it through the original approval ledger.

The preview is side-effect free. Confirmation binds the actor, workspace, edited
transcript, local destination and exact fields. All writes commit together,
including the original quotes, field overrides, approval, tasks and receipt.
"""

import json
from datetime import date
from typing import Literal

from pydantic import Field, field_validator

from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.schemas import Chunk, RunRequest, StrictModel
from meeting_agent.storage import Conflict, NotFound, _hash, _json, _now
from meeting_agent.studio.commitments import is_placeholder
from meeting_agent.studio.distinct import bind_evidence, separate_review
from meeting_agent.studio.minutes import UNASSIGNED, has_condition
from meeting_agent.studio.records import filings, source_record
from meeting_agent.studio.transcript import Versioned, check_version, read_document

SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_task_receipts(
 workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL, preview_hash TEXT NOT NULL,
 run_id TEXT NOT NULL, selected_json TEXT NOT NULL, result_json TEXT NOT NULL,
 created_at TEXT NOT NULL,
 PRIMARY KEY(workspace_id,meeting_id,preview_hash),
 FOREIGN KEY(workspace_id,meeting_id) REFERENCES meetings(workspace_id,meeting_id),
 FOREIGN KEY(workspace_id,run_id) REFERENCES runs(workspace_id,run_id)
);
"""


class Selection(StrictModel):
    refs: list[str] = Field(min_length=1, max_length=5)
    title: str = Field(min_length=1, max_length=200)
    owner: str = Field(min_length=1, max_length=100)
    due_date: date | None = None
    # An optional phrase distinguishes two independently agreed items in one turn.
    phrase: str | None = Field(default=None, min_length=1, max_length=200)
    conditional: bool = False

    @field_validator("owner")
    @classmethod
    def assigned(cls, value):
        if value in UNASSIGNED or is_placeholder(value):
            raise ValueError("specify the owner")
        return value


class Plan(Versioned):
    items: list[Selection] = Field(min_length=1, max_length=30)


class Confirmation(Plan):
    preview_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: Literal["approve"]
    separate_records: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def _plan(doc, plan, actor, workspace):
    check_version(doc, plan)
    turns = {turn["id"]: turn for turn in doc["turns"]}
    selected, anchors = [], set()
    records = filings(doc["turns"])
    for item in plan.items:
        if len(set(item.refs)) != len(item.refs) or set(item.refs) - turns.keys():
            raise NotFound()
        sources = [turns[key] for key in item.refs]
        primary = sources[0]
        phrase = item.phrase or primary["quote"]
        if primary["quote"].count(phrase) != 1 or any(len(t["quote"].strip()) < 4 for t in sources):
            raise Conflict("ambiguous or short source", "invalid_anchor")
        key = (primary["id"], phrase)
        if key in anchors:
            raise Conflict("duplicate source", "duplicate_selection")
        anchors.add(key)
        condition = next(
            (t["quote"] for t in sources if has_condition(t["quote"]) or has_condition(t["text"])),
            None,
        )
        if item.conditional and not condition:
            condition = primary["quote"]
        record = source_record(item.refs, records)
        selected.append(
            {
                **({"source_record": record} if record else {}),
                **item.model_dump(mode="json"),
                "phrase": phrase,
                "condition": condition,
                "sources": [
                    {k: t[k] for k in ("id", "speaker", "text", "quote", "edited")} for t in sources
                ],
            }
        )
    digest = _hash(
        {
            "workspace": workspace,
            "meeting": doc["meeting_id"],
            "actor": actor,
            "revision": doc["revision"],
            "source": doc["source_revision"],
            "target": "local_tasks",
            "items": selected,
        }
    )
    return {"preview_hash": digest, "items": selected, "target": "local_tasks"}


def preview_tasks(store, workspace, meeting_id, plan: Plan, actor):
    with store._connection() as db:
        db.execute("BEGIN")
        preview = _plan(read_document(store, db, workspace, meeting_id), plan, actor, workspace)
        if separate := separate_review(db, workspace, meeting_id, preview):
            preview["separate"] = separate
        return preview


def _evidence(doc, workspace, transcript, selected):
    identifiers = {ref for item in selected for ref in item["refs"]}
    chunks, units = {}, {}
    for index, turn in enumerate(doc["turns"]):
        if turn["id"] not in identifiers:
            continue
        line = len(transcript[: turn["char_start"]].splitlines()) + 1
        if turn["char_start"] and transcript[turn["char_start"] - 1] not in "\r\n":
            line -= 1
        chunk = Chunk(
            chunk_id=f"studio_{turn['id']}",
            meeting_id=doc["meeting_id"],
            workspace_id=workspace,
            source_revision=doc["source_revision"],
            ordinal=index,
            char_start=turn["char_start"],
            char_end=turn["char_end"],
            text=turn["quote"],
            line_start=line,
            line_end=line,
            speaker=turn["original_speaker"],
            timestamp_start=turn["start"],
            timestamp_end=turn["end"],
        )
        chunks[turn["id"]] = chunk
        units[turn["id"]] = build_evidence_units([chunk])[0]
    return list(chunks.values()), units


def _initial(item, item_id, units):
    evidence = [units[key] for key in item["refs"]]
    citations = [
        {
            **{
                k: u[k]
                for k in (
                    "chunk_id",
                    "quote",
                    "workspace_id",
                    "meeting_id",
                    "source_revision",
                    "char_start",
                    "char_end",
                    "line_start",
                    "line_end",
                )
            },
            "evidence_id": u["unit_id"],
        }
        for u in evidence
    ]
    fields = ["title", "condition"] if item["condition"] else ["title"]
    return {
        "item_id": item_id,
        "title": item["phrase"][:200].strip(),
        "owner": None,
        "due_date": None,
        "source_action_quote": item["phrase"],
        "condition": item["condition"],
        "condition_status": "unknown",
        "semantic_status": "conditional" if item["condition"] else "confirmed",
        "citations": citations,
        "field_support": {
            field: {
                "origin": "meeting_explicit",
                "support": "supported",
                "supporting_evidence_ids": [u["unit_id"] for u in evidence],
            }
            for field in fields
        },
    }


def confirm_tasks(store, workspace, meeting_id, plan: Confirmation, actor):
    with store.atomic() as db:
        doc = read_document(store, db, workspace, meeting_id)
        preview = _plan(doc, plan, actor, workspace)
        if preview["preview_hash"] != plan.preview_hash:
            raise Conflict("preview changed", "stale_preview")
        key = (workspace, meeting_id, plan.preview_hash)
        prior = db.execute(
            "SELECT result_json FROM studio_task_receipts WHERE workspace_id=? AND meeting_id=? AND preview_hash=?",
            key,
        ).fetchone()
        if prior:
            prior_result = json.loads(prior[0])
            if plan.separate_records != prior_result.get("separate_records"):
                raise Conflict("separate decision changed", "stale_preview")
            return {**prior_result, "replayed": True}
        separate = separate_review(db, workspace, meeting_id, preview)
        if (separate or {}).get("token") != plan.separate_records:
            raise Conflict("review separately filed work", "separate_review_required")
        distinct = set(separate["indexes"]) if separate else set()
        original = store._require(db, "meetings", workspace, meeting_id)["transcript"]
        chunks, units = _evidence(doc, workspace, original, preview["items"])
        run, created = store.create_run(
            workspace,
            RunRequest(
                meeting_id=meeting_id,
                mode="actions",
                question="从核对过的发言创建本地任务",
                idempotency_key="studio:" + plan.preview_hash,
            ),
            refactor_intent=True,
        )
        if not created:
            raise Conflict("reserved run key already used", "idempotency_conflict")
        rid = run["run_id"]
        store.initialize_refactor_run(workspace, rid, {"task_type": "targeted_actions"}, {})
        store.register_run_evidence(workspace, rid, chunks, list(units.values()))
        actions, patches = [], {}
        for i, item in enumerate(preview["items"]):
            item_id = f"selection_{i + 1}"
            actions.append(_initial(item, item_id, units))
            patches[item_id] = {k: item[k] for k in ("title", "owner", "due_date")}
            if i in distinct:
                patches[item_id]["duplicate_resolution"] = "confirmed_distinct"
        original = store.save_versioned_proposal(workspace, rid, actions, allow_review=True)
        reviewed = store.edit_proposal(
            workspace,
            rid,
            base_hash=original["proposal_hash"],
            base_revision=original["revision"],
            patches=patches,
            reason="已核实同名任务登记编号、负责人及出处不同，分别建立本地任务"
            if distinct
            else "会后核对任务内容、负责人和日期",
            actor_id=actor,
            idempotency_key=plan.preview_hash,
        )
        auth = {"revision": reviewed["revision"], "actor_id": actor}
        store.decide_proposal(workspace, rid, reviewed["proposal_hash"], "approve", **auth)
        tasks = store.execute_proposal(workspace, rid, reviewed["proposal_hash"], **auth)
        if len(tasks) != len(actions) or any(not t.get("task_id") for t in tasks):
            raise Conflict("check existing task before creating", "possible_duplicate")
        if any(t.get("already_created") and t.get("differences") for t in tasks):
            raise Conflict("change existing task instead", "task_already_created")
        for i in distinct:
            if not tasks[i].get("already_created"):
                bind_evidence(db, workspace, tasks[i])
        result = {
            **({"separate_records": plan.separate_records} if separate else {}),
            "task_ids": [t["task_id"] for t in tasks],
            "run_id": rid,
            "created": sum(not t.get("already_created") for t in tasks),
            "replayed": False,
        }
        store.update_run(workspace, rid, status="completed", result=result)
        frozen = [
            {**v, "approved_content_revision": doc["content_revision"]}
            if v.get("source_record")
            else v
            for v in preview["items"]
        ]
        db.execute(
            "INSERT INTO studio_task_receipts VALUES(?,?,?,?,?,?,?)",
            (*key, rid, _json(frozen), _json(result), _now()),
        )
        return result
