"""Workspace search and agenda-oriented briefing. No cross-project inference."""

from datetime import UTC, date, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from meeting_agent.schemas import StrictModel
from meeting_agent.storage import NotFound, _now
from meeting_agent.studio.archive_search import exact_results
from meeting_agent.studio.minutes import excerpt, local_minutes, rank
from meeting_agent.studio.transcript import read_document

SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_library_flags (
 workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL, pinned INTEGER NOT NULL,
 archived INTEGER NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY(workspace_id,meeting_id),
 FOREIGN KEY(workspace_id,meeting_id) REFERENCES meetings(workspace_id,meeting_id)
);
"""


class Flags(StrictModel):
    pinned: bool | None = None
    archived: bool | None = None


class Search(StrictModel):
    mode: Literal["auto", "exact", "related"] = "auto"
    after: date | None = None
    before: date | None = None

    @model_validator(mode="after")
    def time_window(self):
        if self.after and self.before and self.after > self.before:
            raise ValueError("inverted date range")
        return self

    query: str = Field(min_length=1, max_length=200)
    project_id: str | None = Field(default=None, max_length=128)
    offset: int = Field(default=0, ge=0, le=1_000_000)


class Agenda(StrictModel):
    project_id: str = Field(min_length=1, max_length=128)
    topics: list[str] = Field(default_factory=list, max_length=6)
    meeting_ids: list[str] = Field(default_factory=list, max_length=24)
    timezone: str = Field(default="Asia/Shanghai", min_length=1, max_length=100)

    @field_validator("topics")
    @classmethod
    def short_topics(cls, topics):
        if any(not t.strip() or len(t) > 160 for t in topics):
            raise ValueError("one short topic per line")
        return list(dict.fromkeys(t.strip() for t in topics))

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, name):
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown timezone") from None
        return name


def flags(store, workspace, mid, change):
    with store._connection(write=True) as db:
        store._require(db, "meetings", workspace, mid)
        row = db.execute(
            "SELECT * FROM studio_library_flags WHERE workspace_id=? AND meeting_id=?",
            (workspace, mid),
        ).fetchone()
        values = {key: bool(row[key]) if row else False for key in ("pinned", "archived")}
        values.update(change.model_dump(exclude_none=True))
        db.execute(
            """INSERT INTO studio_library_flags VALUES(?,?,?,?,?)
                      ON CONFLICT(workspace_id,meeting_id) DO UPDATE SET
                      pinned=excluded.pinned, archived=excluded.archived, updated_at=excluded.updated_at""",
            (workspace, mid, values["pinned"], values["archived"], _now()),
        )
        return values


def _meetings(db, space, project_id):
    return [
        dict(row)
        for row in db.execute(
            """SELECT m.meeting_id,m.title,NULLIF(m.meeting_date,'') AS meeting_date
           FROM studio_meetings m LEFT JOIN meeting_projects p USING(workspace_id,meeting_id)
           LEFT JOIN studio_library_flags f USING(workspace_id,meeting_id)
           WHERE m.workspace_id=? AND (? IS NULL OR p.project_id=?)
           AND coalesce(f.archived,0)=0 ORDER BY m.meeting_date DESC,m.created_at DESC,m.meeting_id""",
            (space, project_id, project_id),
        )
    ]


def _hit(meeting, turn):
    return {
        **meeting,
        "ref": turn["id"],
        "start": turn["start"],
        "text": excerpt(turn["text"], 320),
        "speaker": turn["speaker"],
        "edited": turn["edited"],
    }


def search(store, workspace, query: Search):
    with store._connection() as db:
        db.execute("BEGIN")
        if query.project_id:
            store._product_project(db, workspace, query.project_id)
        meetings = _meetings(db, workspace, query.project_id)
        if query.after or query.before:
            start = query.after.isoformat() if query.after else ""
            end = query.before.isoformat() if query.before else "9999-12-31"
            meetings = [
                r for r in meetings if r["meeting_date"] and start <= r["meeting_date"] <= end
            ]
        if query.mode != "related":
            results = exact_results(store, db, workspace, query, meetings, _hit)
            if results["matched"] or query.mode == "exact":
                return results
        window = meetings[query.offset : query.offset + 40]
        hits = []
        for meeting in window:
            doc = read_document(store, db, workspace, meeting["meeting_id"])
            term = query.query.casefold()
            exact = [
                t
                for t in doc["turns"]
                if term in t["text"].casefold() or term in (t["speaker"] or "").casefold()
            ]
            passages = exact[:2] or rank(query.query, doc["turns"], 2)
            title_hit = term in meeting["title"].casefold()
            if passages or title_hit:
                hits.append(
                    {
                        **meeting,
                        "exact": bool(exact or title_hit),
                        "hits": [_hit(meeting, t) for t in passages],
                    }
                )
        return {
            "mode": "related",
            "has_more": query.offset + 40 < len(meetings),
            "meetings": sorted(hits, key=lambda item: not item["exact"]),
            "total": len(meetings),
            "checked": len(window),
            "offset": query.offset,
        }


def _overdue(due_date, today):
    try:
        return date.fromisoformat(due_date) < today
    except (TypeError, ValueError):
        return False


def brief(store, workspace, agenda: Agenda):
    today = datetime.now(ZoneInfo(agenda.timezone)).date()
    with store._connection() as db:
        db.execute("BEGIN")
        project = store._product_project(db, workspace, agenda.project_id)
        meetings = _meetings(db, workspace, agenda.project_id)
        requested = set(agenda.meeting_ids)
        if requested - {m["meeting_id"] for m in meetings}:
            raise NotFound()
        selected = (
            [m for m in meetings if m["meeting_id"] in requested] if requested else meetings[:12]
        )
        checked = {m["meeting_id"] for m in selected}
        tasks = []
        for t in store._list_product_tasks(db, workspace, project_id=agenda.project_id):
            if t["meeting_id"] not in checked or t["status"] in {"completed", "cancelled"}:
                continue
            tasks.append(
                {
                    **{
                        k: t[k]
                        for k in (
                            "meeting_id",
                            "task_id",
                            "title",
                            "owner",
                            "status",
                            "due_date",
                            "blocked_reason",
                            "meeting_title",
                        )
                    },
                    "overdue": _overdue(t["due_date"], today),
                }
            )
        tasks.sort(
            key=lambda t: (t["status"] != "blocked", not t["overdue"], t["due_date"] or "9999")
        )
        decisions = [
            dict(row)
            for row in db.execute(
                """SELECT decision_id,meeting_id,title,detail,status,supersedes_id FROM project_decisions
               WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC,decision_id""",
                (workspace, agenda.project_id),
            )
            if row["meeting_id"] in checked
        ]
        topics = [
            {"title": title, "evidence": []} for title in agenda.topics or ["上次会议与后续变化"]
        ]
        for meeting in selected:
            doc = read_document(store, db, workspace, meeting["meeting_id"])
            minutes = local_minutes(doc)
            categories = {}
            for kind in ("proposals", "actions", "risks", "questions", "decisions", "changes"):
                for item in minutes[kind]:
                    for ref in item["refs"]:
                        categories[ref] = kind
            for topic in topics:
                if agenda.topics:
                    turns = rank(topic["title"], doc["turns"], 3)
                else:
                    turns = [
                        t
                        for t in doc["turns"]
                        if categories.get(t["id"]) in {"changes", "decisions", "questions", "risks"}
                    ] or doc["turns"][:1]
                topic["evidence"].extend(
                    {**_hit(meeting, t), "kind": categories.get(t["id"], "excerpt")}
                    for t in turns[:4]
                )
        for topic in topics:
            topic["total_matches"] = len(topic["evidence"])
            topic["evidence"] = topic["evidence"][:12]
        prompts = []
        for t in tasks[:5]:
            lead = (
                "如何解除阻塞"
                if t["status"] == "blocked"
                else "何时能交付"
                if t["overdue"]
                else "进展如何"
            )
            prompts.append(
                {"text": f"{t['owner']} 的「{t['title']}」{lead}？", "task_id": t["task_id"]}
            )
        for topic in topics:
            if not topic["evidence"]:
                prompts.append(
                    {"text": f"「{topic['title']}」缺少相关记录，本次需要明确哪些决策和负责人？"}
                )
            else:
                for hit in topic["evidence"]:
                    if hit["kind"] in {"changes", "questions", "risks"}:
                        prompts.append(
                            {
                                "text": "这项情况有新进展吗？ " + excerpt(hit["text"], 90),
                                "meeting_id": hit["meeting_id"],
                                "ref": hit["ref"],
                            }
                        )
                        break
        return {
            "project": project["name"],
            "date": today.isoformat(),
            "timezone": agenda.timezone,
            "generated_at": datetime.now(UTC).isoformat(),
            "meetings": selected,
            "total": len(meetings),
            "decisions": decisions,
            "topics": topics,
            "tasks": tasks,
            "prompts": prompts,
        }
