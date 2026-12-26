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
from meeting_agent.studio.records import _notice
from meeting_agent.studio.registration_history import registration_leads
from meeting_agent.studio.sources import seconds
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
    resolution: Literal["completed", "cancelled"] | None = None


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


_RECALL = re.compile(r"^(?:>|»|“|\")|[?？]$|上次.{0,12}(?:进度|跟进)|进展如何|进度如何|怎么样了")
_SIGNAL = re.compile(
    r"完成|提交|交付|搞定|卡在|推进|阻塞|进行中|已发|还没|待回复|"
    r"\b(?:done|ongoing|finished|complete[d]?|did|in progress|sent|pending|blocked|working on|haven't|not yet|still|postponed|waiting|ordered)\b",
    re.I,
)
_SHORT = {
    "completed": re.compile(
        r"(?:(?:我)?(?:已|已经)?(?:完成|搞定|交付|提交)了?|(?:it(?:'s| is) |already |i (?:have )?)?(?:done|completed|finished)(?: it)?)",
        re.I,
    ),
    "in_progress": re.compile(
        r"(?:进行中|正在推进|正在处理|in progress|(?:i'm )?working on it)", re.I
    ),
    "blocked": re.compile(r"(?:暂时卡住了?|被阻塞|遇到阻塞|(?:it is |i'm )?blocked)", re.I),
}


def _neighbor(turns, index):
    """Offer context on adjacent status replies. Never infer a reply across a file break."""
    if index + 1 >= len(turns):
        return None
    prompt, reply = turns[index : index + 2]
    if not _RECALL.search(prompt["text"].strip()) or prompt.get("part") != reply.get("part"):
        return None
    text = reply["text"].strip()
    if len(text) > 250 or text.startswith(("#", ">", "»")) or not _SIGNAL.search(text):
        return None
    for field in ("start", "clock"):
        lo, hi = prompt.get(field), reply.get(field)
        if lo is not None and hi is not None:
            if field == "clock":
                lo, hi = seconds(lo), seconds(hi)
            if not 0 <= hi - lo <= 90:
                return None
            break
    return reply


def _reply_status(prompt, reply, task):
    """Only a narrowly phrased, named owner response can have an approval preview."""
    if (
        not reply["speaker"]
        or reply["speaker"].casefold() != task["owner"].casefold()
        or _NOT_FINAL.search(prompt["text"])
        or TENTATIVE.search(prompt["text"])
        or has_condition(prompt["text"])
    ):
        return None
    # Do not infer the subject of a multi-part question, a forwarded quote
    # about someone else, or a statement with remaining open work.
    question = normalize(prompt["text"])
    title = normalize(task["title"])
    owner = normalize(task["owner"])
    allowed = {title, owner + title, owner + "to" + title}
    if question not in allowed and question not in {
        (person + title + suffix)
        for person in ("", owner)
        for suffix in ("完成了吗", "做完了吗", "进度如何", "进展如何", "怎么样了", "完成了么")
    }:
        return None
    answer = reply["text"].strip(" \t。.!！")
    return next((key for key, pattern in _SHORT.items() if pattern.fullmatch(answer)), None)


def _leads(db, workspace, doc, actor):
    if not doc.get("project_id"):
        return []
    tasks = task_rows(db, workspace, doc["project_id"])
    registrations = registration_leads(db, workspace, doc, actor, tasks)
    return title_leads(workspace, doc, actor, tasks, registrations)


def title_leads(workspace, doc, actor, tasks, registrations):
    by_title = defaultdict(list)
    for t in tasks:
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
        return registrations
    by_prefix = defaultdict(list)
    for title in by_title:
        by_prefix[title[:4]].append(title)
    hits = defaultdict(list)
    for index, turn in enumerate(doc["turns"]):
        if _notice(turn) is not None:
            continue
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
            reply = _neighbor(doc["turns"], index) if len(titles) == 1 and state is None else None
            if reply:
                adjacent = normalize(reply["text"])
                if any(
                    other != title and adjacent.startswith(other, i)
                    for i in range(len(adjacent) - 3)
                    for other in by_prefix.get(adjacent[i : i + 4], ())
                ):
                    reply = None
            hits[title].append((turn, state, reply))
    leads = []
    for title, statements in hits.items():
        prompt, _, reply = statements[-1]
        turn = reply or prompt
        for t in by_title[title]:
            states = [s or (_reply_status(v, rep, t) if rep else None) for v, s, rep in statements]
            state = states[-1]
            if len(by_title[title]) != 1 or len({s for s in states if s}) > 1:
                issue = "ambiguous"
            elif (
                not (doc["meeting_date"] and t["meeting_date"])
                or doc["meeting_date"] == t["meeting_date"]
            ):
                issue = "check_dates"
            elif t["condition_unresolved"] or t["status"] == "blocked":
                issue = "blocked"
            elif not state:
                issue = "check_reply" if reply else "check_status"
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
                "refs": [v["id"] for v, _, _ in statements[-3:]] + ([reply["id"]] if reply else []),
                "ref": turn["id"],
                "text": turn["text"],
                "speaker": turn["speaker"],
            }
            if reply:
                proposal["prompt"] = {k: prompt[k] for k in ("id", "speaker", "text")}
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
    # A tracker observation is a separate event, not evidence of why it
    # was closed. Conflicting ordinary progress warrants a manual check.
    if registrations:
        indexed = {row["task_id"]: row for row in registrations}
        for lead in leads:
            if lead.get("suggested") and lead["task_id"] in indexed:
                row = indexed[lead["task_id"]]
                row.pop("resolutions", None)
                row["issue"] = "ambiguous"
        leads = [row for row in leads if row["task_id"] not in indexed] + registrations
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
            if payload.resolution != receipt.get("resolution"):
                raise Conflict("resolution does not match receipt", "stale_followup")
            if receipt["task_version"] != payload.task_version + 1:
                raise Conflict("wrong version", "stale_task_version")
            return {**receipt, "replayed": True}
        lead = next(
            (
                r
                for r in _leads(db, workspace, doc, actor)
                if r["task_id"] == payload.task_id
                and r["task_version"] == payload.task_version
                and (
                    r.get("resolutions", {}).get(payload.resolution)
                    if payload.resolution
                    else r.get("preview_hash")
                )
                == payload.preview_hash
            ),
            None,
        )
        if not lead:
            raise Conflict("stale recommendation", "stale_followup")
        if payload.resolution:
            lead.pop("resolutions", None)
            lead.update(preview_hash=payload.preview_hash, resolution=payload.resolution)
        patch = {"status": payload.resolution or lead["suggested"]}
        if lead["suggested"] == "blocked":
            patch["blocked_reason"] = "经后续会议核对，进度受阻。请与负责人确认解除条件。"
        task = store.update_task_progress(
            workspace,
            lead["task_id"],
            base_version=payload.task_version,
            patch=patch,
            actor_id=actor,
            reason=f"核对后续会议《{doc['title']}》第 {lead['ref'][1:]} 段后确认进度"
            + (
                f"（核对 {lead['registration']['id']} 关闭原因后人工选择）"
                if payload.resolution
                else ""
            ),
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
            "refs": lead["refs"],
            "replayed": False,
            **({"resolution": payload.resolution} if payload.resolution else {}),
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
                    "prompt": evidence.get("prompt"),
                    **(
                        {"registration": evidence["registration"]}
                        if evidence.get("registration")
                        else {}
                    ),
                    "refs": evidence.get("refs", [evidence["ref"]]),
                }
        return task
