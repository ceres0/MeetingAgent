"""Reconcile a local approval with a later *record* of an external closure.

No remote I/O. An identifier alone is only a lead. Closing a ticket never
implies the reason (fulfilled, cancelled, duplicate or transferred).
"""

import json
import re
from collections import defaultdict

from meeting_agent.storage import _hash
from meeting_agent.studio.records import (
    _ACTION,
    _RECEIPT,
    _STATE,
    _key,
    _notice,
    _same_title,
    without_locator,
)

_SUMMARY = re.compile(
    r"^(ACTION-\d{1,12})(?::| --) (.{1,100}?) to (.+?) -- due (\d{4}-\d\d-\d\d) -- (OPEN|PENDING|CLOSED)$",
    re.I,
)


def events(turns):
    lookups = {}
    changes = defaultdict(list)
    new = set()
    for i, t in enumerate(turns):
        body = _notice(t)
        if not body:
            continue
        if m := _RECEIPT.fullmatch(body):
            new.add(m[1].upper())
        if m := _SUMMARY.fullmatch(body):
            lookups[t["part"], m[1].upper()] = (i, t, m[2], m[3], m[4], m[5].lower())
        if m := _STATE.fullmatch(body):
            identity = m[2].upper()
            prior = lookups.get((t["part"], identity))
            changes[identity].append(
                (
                    t,
                    "closed" if m[1].lower() == "closed" else "reopened",
                    prior if prior and i - prior[0] <= 12 else None,
                )
            )
    return {k: v for k, v in changes.items() if k not in new}


def _approved(db, workspace, project, targets, *, meeting_ids=None):
    # Use immutable approved rows, never a generated task title or a caller's
    # assertion of the previous ID. Only query this one workspace/project.
    by_key = defaultdict(dict)
    ids = tuple(meeting_ids or ())
    if meeting_ids is not None and not ids:
        return by_key
    bounded = " AND r.meeting_id IN (" + ",".join("?" for _ in ids) + ")" if ids else ""
    for row in db.execute(
        """
        SELECT r.meeting_id,r.result_json,r.selected_json,
            COALESCE((SELECT MAX(e.revision) FROM studio_edits e
                WHERE e.meeting_id=r.meeting_id AND e.workspace_id=r.workspace_id
                AND e.kind IN ('speaker','alias','text','context','speakers','undo_speakers','terms','undo_terms')),0) AS current_revision
        FROM studio_task_receipts r
        JOIN meeting_projects p USING(workspace_id,meeting_id)
        WHERE r.workspace_id=? AND p.project_id=? AND instr(r.selected_json,'"source_record"')>0
        """
        + bounded
        + " ORDER BY r.created_at,r.preview_hash",
        (workspace, project, *ids),
    ):
        approved = json.loads(row["selected_json"])
        ids = json.loads(row["result_json"])["task_ids"]
        for task_id, item in zip(ids, approved, strict=True):
            record = item.get("source_record") or {}
            identity = record.get("id")
            if (
                identity
                and (targets is None or identity in targets)
                and record.get("state") in {"created", "reopened"}
            ):
                by_key[identity].setdefault(
                    task_id,
                    (
                        row["meeting_id"],
                        item,
                        row["current_revision"] != item.get("approved_content_revision", 0),
                    ),
                )
    return by_key


_TRANSITION = re.compile(r"\b(?:created|closed|re-?opened)\s+(action-\d{1,12})\b", re.I)


def _superseded(db, workspace, doc):
    """A later or undated notice can block a shortcut, never create one."""
    if not doc.get("meeting_date"):
        return set()
    found = set()
    for row in db.execute(
        """
        SELECT m.transcript FROM studio_meetings m
        JOIN meeting_projects p USING(workspace_id,meeting_id)
        LEFT JOIN studio_library_flags f USING(workspace_id,meeting_id)
        WHERE m.workspace_id=? AND p.project_id=? AND m.meeting_id<>?
        AND (m.meeting_date IS NULL OR m.meeting_date>=?) AND COALESCE(f.archived,0)=0
        AND instr(lower(m.transcript),'action-')>0
        """,
        (workspace, doc["project_id"], doc["meeting_id"], doc["meeting_date"]),
    ):
        found.update(t.upper() for t in _TRANSITION.findall(row[0]))
    return found


def _retitled(item):
    written = item["sources"][0]["text"]
    match = _ACTION.match(written)
    return not match or not _same_title(without_locator(match[1]), item["title"])


def registration_leads(db, workspace, doc, actor, tasks):
    changes = events(doc["turns"])
    if not changes or not doc.get("project_id"):
        return []
    if db.execute(
        "SELECT 1 FROM studio_library_flags WHERE workspace_id=? AND meeting_id=? AND archived=1",
        (workspace, doc["meeting_id"]),
    ).fetchone():
        return []
    approvals = _approved(db, workspace, doc["project_id"], changes)
    later = _superseded(db, workspace, doc) if approvals else set()
    by_task = {
        t["task_id"]: t for t in tasks if not t["archived"] and t["meeting_id"] != doc["meeting_id"]
    }
    leads = []
    for identity, history in changes.items():
        options = approvals.get(identity, {})
        turn, state, lookup = history[-1]
        for tid, (source_id, item, edited) in options.items():
            t = by_task.get(tid)
            if not t or t["meeting_id"] != source_id:
                continue
            if (
                t["meeting_date"]
                and doc["meeting_date"]
                and t["meeting_date"] > doc["meeting_date"]
            ):
                continue
            if state == "closed" and t["status"] in {"completed", "cancelled"}:
                continue
            if (
                len(history) == 1
                and state == "reopened"
                and t["status"] not in {"completed", "cancelled"}
            ):
                continue
            original = item["source_record"]
            info = {
                "id": identity,
                "state": state,
                "assignee": original["assignee"],
                "due": original["due"],
                "source_ref": item["refs"][0],
                "origin": item["sources"][0]["text"],
            }
            row = {
                "task_id": tid,
                "task_version": t["version"],
                "meeting_id": source_id,
                "meeting_title": t["meeting_title"],
                "meeting_date": t["meeting_date"],
                "title": t["title"],
                "owner": t["owner"],
                "status": t["status"],
                "suggested": None,
                "ref": turn["id"],
                "text": turn["text"],
                "speaker": turn["speaker"],
                "refs": [turn["id"]],
                "registration": info,
            }
            if lookup:
                row["prompt"] = {k: lookup[1][k] for k in ("id", "speaker", "text")}
                row["refs"].insert(0, lookup[1]["id"])
            if len(options) != 1 or len(history) != 1:
                issue = "ambiguous"
            elif state == "reopened":
                issue = "record_reopened"
            elif not lookup:
                issue = "record_id_only"
            elif (
                lookup[5] != "open"
                or _key(lookup[2]) != _key(original["assignee"])
                or _key(lookup[3]) != _key(item["title"])
                or lookup[4] != original["due"]
            ):
                issue = "record_difference"
            elif (
                not t["meeting_date"]
                or not doc["meeting_date"]
                or t["meeting_date"] == doc["meeting_date"]
            ):
                issue = "check_dates"
            elif identity in later:
                issue = "record_newer"
            elif (
                edited
                or _retitled(item)
                or t["title"] != item["title"]
                or t["owner"] != item["owner"]
            ):
                issue = "record_edited"
            elif t["condition_unresolved"] or t["status"] == "blocked":
                issue = "blocked"
            else:
                issue = "record_verify"
            row["issue"] = issue
            if issue == "record_verify":
                binding = [
                    workspace,
                    actor,
                    doc["project_id"],
                    doc["meeting_id"],
                    doc["source_revision"],
                    doc["content_revision"],
                    row,
                ]
                row["resolutions"] = {
                    answer: _hash([*binding, answer]) for answer in ("completed", "cancelled")
                }
            leads.append(row)
    return leads
