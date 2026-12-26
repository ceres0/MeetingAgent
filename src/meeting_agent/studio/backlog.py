"""Read-only review of earlier, still active tasks in one project.

The preview is a directory of evidence, never authority to change progress.
The current meeting view must resolve a fresh lead before the user can act.
"""

from collections import defaultdict
from typing import Literal

from pydantic import Field

from meeting_agent.schemas import StrictModel
from meeting_agent.studio.continuity import _meetings
from meeting_agent.studio.followups import title_leads
from meeting_agent.studio.library import task_rows
from meeting_agent.studio.registration_history import _approved, events
from meeting_agent.studio.transcript import read_document

SIZE = 20


class ReviewQuery(StrictModel):
    project_id: str = Field(min_length=1, max_length=128)
    category: Literal["all", "observed", "unmatched", "blocked"] = "all"
    offset: int = Field(ge=0, le=1000000, default=0)


def _later(meeting, task):
    # Unknown dates and same-day discussions do not establish an order.
    return bool(
        meeting["meeting_date"]
        and task["meeting_date"]
        and meeting["meeting_date"] > task["meeting_date"]
    )


def _source(meeting, ref, kind, number=None, conflict=False):
    return {
        "meeting_id": meeting["meeting_id"],
        "title": meeting["title"],
        "meeting_date": meeting["meeting_date"],
        "ref": ref,
        "kind": kind,
        "number": number,
        "needs_check": conflict,
    }


def _observations(store, db, workspace, actor, project, items, active, older):
    owned = _approved(db, workspace, project, None)
    registered = defaultdict(dict)
    for number, assignments in owned.items():
        for tid, (source, _, edited) in assignments.items():
            if tid in older and older[tid]["meeting_id"] == source:
                registered[number][tid] = edited or len(assignments) != 1
    ordinary = set(older) - {tid for group in registered.values() for tid in group}
    seen = {}
    for meeting in items:
        if not meeting["meeting_date"]:
            continue
        # Reverse chronology: only the newest qualifying observation per task.
        if not any(tid not in seen and _later(meeting, t) for tid, t in older.items()):
            break
        doc = read_document(store, db, workspace, meeting["meeting_id"])
        if registered:
            for identity, history in events(doc["turns"]).items():
                turn, state, _ = history[-1]
                for tid, ambiguous in registered.get(identity, {}).items():
                    if tid in seen or not _later(meeting, older[tid]):
                        continue
                    seen[tid] = _source(
                        meeting, turn["id"], state, identity, ambiguous or len(history) != 1
                    )
        if not ordinary or ordinary <= seen.keys():
            continue
        # Use the same rules as the destination, including same-title conflicts.
        for lead in title_leads(workspace, doc, actor, active, []):
            tid = lead["task_id"]
            if tid not in ordinary or tid in seen or not _later(meeting, older[tid]):
                continue
            seen[tid] = _source(meeting, lead["ref"], "mention", conflict=True)
    return seen


def review(store, workspace, query, actor):
    project = query.project_id
    with store._connection() as db:
        db.execute("BEGIN")
        store._product_project(db, workspace, project)
        items = _meetings(db, workspace, project)
        remaining = {m["meeting_id"] for m in items[12:]}
        active = [
            t
            for t in task_rows(db, workspace, project)
            if not t["archived"] and t["status"] not in {"completed", "cancelled"}
        ]
        earlier = {t["task_id"]: t for t in active if t["meeting_id"] in remaining}
        observed = (
            _observations(store, db, workspace, actor, project, items, active, earlier)
            if earlier
            else {}
        )
    blocked = {
        tid for tid, v in earlier.items() if v["status"] == "blocked" or v["condition_unresolved"]
    }
    groups = {
        "all": set(earlier),
        "unmatched": set(earlier) - observed.keys(),
        "observed": set(observed),
        "blocked": blocked,
    }

    def priority(tid):
        v = earlier[tid]
        return (
            tid not in blocked,
            tid not in observed,
            v["due_date"] or "9999",
            v["meeting_date"] or "9999",
            tid,
        )

    ids = sorted(groups[query.category], key=priority)
    output = []
    for tid in ids[query.offset : query.offset + SIZE]:
        t = earlier[tid]
        output.append(
            {
                **{
                    k: t[k]
                    for k in (
                        "task_id",
                        "version",
                        "title",
                        "owner",
                        "due_date",
                        "status",
                        "meeting_id",
                        "meeting_title",
                        "meeting_date",
                    )
                },
                "evidence": observed.get(tid),
            }
        )
    return {
        "counts": {k: len(v) for k, v in groups.items()},
        "category": query.category,
        "offset": query.offset,
        "page_size": SIZE,
        "has_more": query.offset + SIZE < len(ids),
        "tasks": output,
    }
