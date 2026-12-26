"""Match an explicit progress report to an earlier task in the same project.

Lexical matches are leads only. A valid status preview and a human confirmation
are both necessary. The original meeting and task approval never change.
"""

import json
import re
from collections import defaultdict
from typing import Literal

from pydantic import Field

from meeting_agent.storage import Conflict, _hash, _json, _now
from meeting_agent.studio.library import task_rows
from meeting_agent.studio.minutes import OPEN, TENTATIVE, has_condition, sentences
from meeting_agent.studio.transcript import Versioned, check_version, read_document

SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_followups (
 workspace_id TEXT NOT NULL,meeting_id TEXT NOT NULL,task_id TEXT NOT NULL,
 preview_hash TEXT NOT NULL,source_revision TEXT NOT NULL,content_revision INTEGER NOT NULL,
 excerpt TEXT NOT NULL,actor TEXT NOT NULL,receipt TEXT NOT NULL,created_at TEXT NOT NULL,
 PRIMARY KEY(workspace_id,preview_hash),
 FOREIGN KEY(workspace_id,meeting_id) REFERENCES meetings(workspace_id,meeting_id),
 FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
CREATE INDEX IF NOT EXISTS studio_followups_by_meeting ON studio_followups(workspace_id,meeting_id);
"""
_STATUS = {
    "blocked": re.compile(r"被阻塞|卡在|暂时卡住|遇到阻塞|暂时无法继续|\bis blocked\b", re.I),
    "completed": re.compile(
        r"(?:已经?|已全部)(?:全部)?(?:完成|交付|提交|结束|搞定|收尾)|完成了|交付完毕|\b(?:is done|has been completed)\b",
        re.I,
    ),
    "in_progress": re.compile(
        r"正在(?:处理|推进|进行|整理|编写)|进行中|已开始|\bin progress\b", re.I
    ),
}
_NOT_FINAL = re.compile(
    r"不|未|没|取消|撤销|据说|听说|假设|准备|争取|估计|预计|计划|可能|能否|如果|希望|需要|可能|将要|明天|(?:will|not|never)\b",
    re.I,
)


class Followup(Versioned):
    task_id: str = Field(min_length=1, max_length=128)
    task_version: int = Field(ge=1)
    preview_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["confirm"]


def normalize(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def _progress(text):
    if (
        _NOT_FINAL.search(text)
        or has_condition(text)
        or OPEN.search(text)
        or TENTATIVE.search(text)
    ):
        return None
    states = [state for state, pattern in _STATUS.items() if pattern.search(text)]
    return states[0] if len(states) == 1 else None


def _leads(db, workspace, doc, actor):
    if not doc.get("project_id"):
        return []
    by_title = defaultdict(list)
    for t in task_rows(db, workspace, doc["project_id"]):
        if (
            t["archived"]
            or t["meeting_id"] == doc["meeting_id"]
            or t["status"] in {"cancelled", "completed"}
        ):
            continue
        if t["meeting_date"] and doc["meeting_date"]:
            if t["meeting_date"] > doc["meeting_date"]:
                continue
        elif t["meeting_created"] > doc["created_at"]:
            continue
        title = normalize(t["title"])
        if len(title) >= 4:
            by_title[title].append(t)
    if not by_title:
        return []
    by_prefix = defaultdict(list)
    for title in by_title:
        by_prefix[title[:4]].append(title)
    hits = defaultdict(list)
    for turn in doc["turns"]:
        normal = normalize(turn["text"])
        titles = {
            title
            for i in range(len(normal) - 3)
            for title in by_prefix.get(normal[i : i + 4], ())
            if normal.startswith(title, i)
        }
        for title in titles:
            # A report of completed work in the adjacent sentence is not
            # evidence about the task whose name we matched.
            relevant = [s for s in sentences(turn["text"]) if title in normalize(s)]
            state = _progress(relevant[0]) if len(titles) == len(relevant) == 1 else None
            hits[title].append((turn, state))
    leads = []
    for title, statements in hits.items():
        turn, state = statements[-1]
        for t in by_title[title]:
            if len(by_title[title]) != 1 or len({s for _, s in statements if s}) > 1:
                issue = "ambiguous"
            elif (
                not (doc["meeting_date"] and t["meeting_date"])
                or doc["meeting_date"] == t["meeting_date"]
            ):
                issue = "check_dates"
            elif t["condition_unresolved"] or t["status"] == "blocked":
                issue = "blocked"
            elif not state:
                issue = "check_status"
            elif state == t["status"]:
                continue
            else:
                issue = None
            proposal = {
                "task_id": t["task_id"],
                "title": t["title"],
                "owner": t["owner"],
                "status": t["status"],
                "meeting_id": t["meeting_id"],
                "meeting_title": t["meeting_title"],
                "meeting_date": t["meeting_date"],
                "task_version": t["version"],
                "suggested": None if issue else state,
                "issue": issue,
                "refs": [v["id"] for v, _ in statements[-3:]],
                "ref": turn["id"],
                "text": turn["text"],
                "speaker": turn["speaker"],
            }
            if not issue:
                proposal["preview_hash"] = _hash(
                    [
                        workspace,
                        actor,
                        doc["meeting_id"],
                        doc["source_revision"],
                        doc["content_revision"],
                        proposal,
                    ]
                )
            leads.append(proposal)
    return leads


def followups(store, workspace, doc, actor):
    if not doc.get("project_id"):
        return {"followups": [], "applied": []}
    with store._connection() as db:
        db.execute("BEGIN")
        leads = _leads(db, workspace, doc, actor)
        applied = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT receipt FROM studio_followups WHERE workspace_id=? AND meeting_id=? ORDER BY created_at DESC",
                (workspace, doc["meeting_id"]),
            )
        ]
        already = {
            r["task_id"] for r in applied if r["content_revision"] == doc["content_revision"]
        }
        return {
            "followups": [lead for lead in leads if lead["task_id"] not in already],
            "applied": applied,
        }


def apply_followup(store, workspace, meeting_id, payload, actor):
    with store.atomic() as db:
        doc = read_document(store, db, workspace, meeting_id)
        check_version(doc, payload)
        previous = db.execute(
            """SELECT receipt FROM studio_followups WHERE workspace_id=? AND meeting_id=?
               AND task_id=? AND preview_hash=? AND actor=?""",
            (workspace, meeting_id, payload.task_id, payload.preview_hash, actor),
        ).fetchone()
        if previous:
            receipt = json.loads(previous[0])
            if receipt["task_version"] != payload.task_version + 1:
                raise Conflict("wrong version", "stale_task_version")
            return {**receipt, "replayed": True}
        lead = next(
            (
                r
                for r in _leads(db, workspace, doc, actor)
                if r["task_id"] == payload.task_id
                and r["task_version"] == payload.task_version
                and r.get("preview_hash") == payload.preview_hash
            ),
            None,
        )
        if not lead:
            raise Conflict("stale recommendation", "stale_followup")
        patch = {"status": lead["suggested"]}
        if lead["suggested"] == "blocked":
            patch["blocked_reason"] = "经后续会议核对，进度受阻。请与负责人确认解除条件。"
        task = store.update_task_progress(
            workspace,
            lead["task_id"],
            base_version=payload.task_version,
            patch=patch,
            actor_id=actor,
            reason=f"核对后续会议《{doc['title']}》第 {lead['ref'][1:]} 段后确认进度",
            idempotency_key="followup:" + payload.preview_hash,
        )
        receipt = {
            "task_id": task["task_id"],
            "title": task["title"],
            "owner": task["owner"],
            "task_version": task["version"],
            "status": task["status"],
            "ref": lead["ref"],
            "content_revision": doc["content_revision"],
            "replayed": False,
        }
        db.execute(
            "INSERT INTO studio_followups VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                workspace,
                meeting_id,
                task["task_id"],
                payload.preview_hash,
                doc["source_revision"],
                doc["content_revision"],
                _json(lead),
                actor,
                _json(receipt),
                _now(),
            ),
        )
        return receipt


def task_detail(store, workspace, task_id):
    """Attach the frozen later-meeting statement to its task history version."""
    with store._connection() as db:
        db.execute("BEGIN")
        task = store._product_task_result(db, store._product_task(db, workspace, task_id))
        history = {event["version"]: event for event in task["history"]}
        for row in db.execute(
            """SELECT meeting_id, excerpt,receipt,content_revision FROM studio_followups
               WHERE workspace_id=? AND task_id=?""",
            (workspace, task_id),
        ):
            receipt = json.loads(row["receipt"])
            evidence = json.loads(row["excerpt"])
            event = history.get(receipt["task_version"])
            if event and event["idempotency_key"] == "followup:" + evidence["preview_hash"]:
                event["followup"] = {
                    "meeting_id": row["meeting_id"],
                    "content_revision": row["content_revision"],
                    "ref": evidence["ref"],
                    "speaker": evidence["speaker"],
                    "text": evidence["text"],
                }
        return task
