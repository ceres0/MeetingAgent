"""Read task anchors, later records and ordinary replies without writing progress."""

from collections import Counter
from dataclasses import dataclass, field

from meeting_agent.storage import NotFound
from meeting_agent.studio.archive_search import _bounds
from meeting_agent.studio.followups import normalize, title_leads
from meeting_agent.studio.inquiry_sources import endpoints
from meeting_agent.studio.library import task_rows
from meeting_agent.studio.records import _key
from meeting_agent.studio.registration_history import _approved, events

MAX_TASKS = 5
FOLLOW = {
    "waiting": "执行前提是否已满足？需要谁来确认？",
    "closed": "记录已关闭。是已交付、取消，还是转到其他地方？",
    "reopened": "记录已重开。还剩哪些工作，谁来跟进？",
    "reported": "后续提到已完成。可以核对交付物并确认进度吗？",
    "in_progress": "后续提到正在推进。余下的交付时间如何安排？",
    "blocked": "后续提到阻塞。谁能帮助解除限制？",
    "gap": "没有找到可确认的后续。最新进展和交付时间是什么？",
    "mention": "只找到同名提及。谈的是同一项工作吗，进度如何？",
    "conflict": "记录的状态或归属有差异。当前由谁负责，以哪次确认为准？",
    "undated": "日期不足以确定先后。能补充会议日期或确认顺序吗？",
    "unverified": "还没查完依据。下次会上需要确认什么？",
    "unassigned": "来源已变动。原先的分工是否仍然有效？",
}


@dataclass
class Work:
    task: dict
    origin: dict | None = None
    identity: str = ""
    ambiguous: bool = False
    changed: bool = False
    later: list = field(default_factory=list)
    context: dict = field(default_factory=dict)
    scanned: bool = False
    registration: dict = field(default_factory=dict)
    uncertain_date: bool = False

    def after(self, row):
        first = self.task["meeting_date"]
        if row["meeting_id"] == self.task["meeting_id"]:
            return False
        if not first or not row["meeting_date"] or row["meeting_date"] == first:
            self.uncertain_date = True
            return False
        return row["meeting_date"] > first

    def verdict(self):
        if self.ambiguous:
            return "conflict"
        if self.changed:
            return "unassigned"
        if self.task["condition_unresolved"] or self.task["status"] == "blocked":
            return "waiting"
        if not self.scanned or not self.origin:
            return "unverified"
        if self.uncertain_date or not self.task["meeting_date"]:
            return "undated"
        if self.later:
            states = {v.get("signal") for v in self.later if v.get("signal")}
            if len(states) > 1:
                return "conflict"
            return self.later[0].get("signal") or "mention"
        return "gap"

    def finding(self, *, incomplete=False):
        task = self.task
        rows = sorted(self.later, key=lambda t: t["meeting_date"] or "", reverse=True)
        self.later[:] = rows
        verdict = self.verdict()
        if incomplete and verdict in {"gap", "mention"}:
            verdict = "unverified"
        query = FOLLOW[verdict]
        evidence = [self.origin] if self.origin else []
        shown = rows[:2]
        if len(rows) > 2 and verdict == "conflict":
            alternate = next(
                (
                    v
                    for v in rows[1:]
                    if v.get("signal") and v.get("signal") != rows[0].get("signal")
                ),
                None,
            )
            if alternate:
                shown = [rows[0], alternate]
        for hit in shown:
            detail = self.context.get((hit["meeting_id"], hit["ref"]))
            if detail and detail["kind"] != "reply":
                evidence.append(detail)
            evidence.append(hit)
            if detail and detail["kind"] == "reply":
                evidence.append(detail)
                if verdict == "mention":
                    query = "相邻答复是否在说这项任务？请向当前责任人核实进展。"
        return {
            "task_id": task["task_id"],
            "version": task["version"],
            "owner": task["owner"],
            "title": task["title"],
            "status": task["status"],
            "due_date": task["due_date"],
            "identity": self.identity or None,
            "verdict": verdict,
            "question": query,
            "evidence": evidence,
        }


def open_tasks(room, project, task_id, subject, blocked):
    tasks = [
        t
        for t in task_rows(room.db, room.workspace, project, meeting_ids=room.scope)
        if t["meeting_id"] in room.scope
        and not t["archived"]
        and t["status"] not in {"completed", "cancelled"}
    ]
    by_name = Counter(normalize(t["title"]) for t in tasks)
    if task_id:
        tasks = [v for v in tasks if v["task_id"] == task_id]
        if not tasks:
            raise NotFound()
    elif subject:
        tasks = [
            v
            for v in tasks
            if _bounds(v["title"], subject.casefold())
            or v["owner"]
            and v["owner"].casefold() == subject.casefold()
        ]
    if blocked:
        tasks = [v for v in tasks if v["status"] == "blocked" or v["condition_unresolved"]]
    tasks.sort(
        key=lambda x: (
            not x["condition_unresolved"] and x["status"] != "blocked",
            x["due_date"] or "9999",
            x["meeting_date"] or "9999",
            x["title"],
            x["task_id"],
        )
    )
    return [Work(t, ambiguous=by_name[normalize(t["title"])] > 1) for t in tasks[:MAX_TASKS]], len(
        tasks
    )


def registration_tasks(room, project, number):
    """Resolve only immutable in-scope approvals. A bare ID is not proof of identity."""
    options = _approved(room.db, room.workspace, project, {number}, meeting_ids=room.scope).get(
        number, {}
    )
    if len(options) != 1:
        return [], len(options)
    (tid,) = options
    # A completed or cancelled item is outside the open-work queue.
    try:
        return open_tasks(room, project, tid, "", False)
    except NotFound:
        return [], 0


def read_origins(room, project, work):
    by_task = {w.task["task_id"]: w for w in work}
    approved = _approved(room.db, room.workspace, project, None, meeting_ids=room.scope)
    for number, rows in approved.items():
        ids = rows.keys() & by_task.keys()
        for tid in ids:
            mid, item, edited = rows[tid]
            w = by_task[tid]
            if w.task["meeting_id"] != mid:
                continue
            w.identity = number
            w.registration = item["source_record"]
            w.ambiguous = sum(1 for origin, _, _ in rows.values() if origin in room.scope) > 1
            w.changed = (
                edited or w.task["title"] != item["title"] or w.task["owner"] != item["owner"]
            )
    for w in work:
        t = w.task
        mid = t["meeting_id"]
        if not (doc := room.read(mid)):
            continue
        for anchor in t["citations"]:
            start = anchor["char_start"]
            first = next(
                (
                    turn
                    for turn in doc["turns"]
                    if isinstance(start, int) and turn["char_start"] <= start < turn["char_end"]
                ),
                None,
            )
            if first:
                w.origin = room.quote(
                    mid, first, "origin", _bounds(first["text"], t["title"].casefold())
                )
                w.changed |= bool(
                    first["edited"]
                    or t["approved"]["title"] != t["title"]
                    or t["approved"]["owner"] != t["owner"]
                )
                break
    return sum(w.origin is not None for w in work)


def search_records(room, work):
    batch = [w for w in work if w.identity]
    for w in batch:
        w.scanned = True
    for row in endpoints(list(room.candidates([w.identity for w in batch]))):
        mid = row["meeting_id"]
        if not (doc := room.read(mid)):
            continue
        notices = events(doc["turns"])
        for w in batch:
            if not (matches := notices.get(w.identity)) or not w.after(row):
                continue
            if len(matches) > 1:
                w.ambiguous = True
            for turn, signal, detail in reversed(matches):
                w.later.append({**room.quote(mid, turn, "notice"), "signal": signal})
                if detail:
                    if (
                        _key(detail[2]) != _key(w.registration["assignee"])
                        or _key(detail[3]) != _key(w.task["title"])
                        or detail[4] != w.registration["due"]
                    ):
                        w.ambiguous = True
                    w.context[mid, turn["id"]] = room.quote(mid, detail[1], "record")
    return sum(bool(w.later) for w in batch)


def search_titles(room, work):
    batch = [w for w in work if not w.identity or not w.later]
    for w in batch:
        w.scanned = True
    terms = [w.task["title"] for w in batch if len(normalize(w.task["title"])) >= 4]
    matches = 0
    if not terms:
        return matches
    for row in endpoints(list(room.candidates(terms))):
        mid = row["meeting_id"]
        if not (doc := room.read(mid)):
            continue
        for w in batch:
            subject = w.task["title"].casefold()
            if len(normalize(subject)) < 4:
                continue
            for turn in reversed(doc["turns"]):
                if (loc := _bounds(turn["text"], subject)) and w.after(row):
                    w.later.append(room.quote(mid, turn, "mention", loc))
                    matches += 1
                    break
    return matches


def check_replies(room, work):
    """Interrogate observed mentions. Do not reuse approval tokens or imply completion."""
    checked = 0
    for w in work:
        for hit in w.later:
            if hit["kind"] != "mention":
                continue
            mid = hit["meeting_id"]
            doc = room.books[mid]
            leads = title_leads(room.workspace, doc, "inquiry", [w.task], [])
            if not leads:
                continue
            lead = leads[0]
            if lead.get("issue") == "ambiguous":
                w.ambiguous = True
            catalog = {s["id"]: s for s in doc["turns"]}
            if lead.get("prompt") and lead["prompt"]["id"] == hit["ref"]:
                reply = catalog[lead["ref"]]
                w.context[mid, hit["ref"]] = {
                    **room.quote(mid, reply, "reply"),
                    "same_owner_label": bool(
                        reply["speaker"]
                        and w.task.get("owner")
                        and reply["speaker"].casefold() == w.task["owner"].casefold()
                    ),
                }
            elif lead.get("issue") == "ambiguous" and len(lead["refs"]) > 1:
                w.context[mid, hit["ref"]] = room.quote(mid, catalog[lead["refs"][-2]], "mention")
            if lead.get("suggested") and not w.changed:
                state = lead["suggested"]
                hit["signal"] = "reported" if state == "completed" else state
            if (mid, hit["ref"]) in w.context or hit.get("signal"):
                checked += 1
    return checked
