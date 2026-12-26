"""Pick cited history for an agenda without displacing the most recent action scope."""

import re
from dataclasses import dataclass, field
from itertools import zip_longest

from meeting_agent.studio.archive_search import _bounds, possible_any, window
from meeting_agent.studio.issues import Issue, issue_key
from meeting_agent.studio.minutes import excerpt, local_minutes, rank
from meeting_agent.studio.outcomes import agenda
from meeting_agent.studio.transcript import read_document

HISTORICAL = 12
MAX_EVIDENCE = 12
POINTS = ("proposals", "actions", "risks", "questions", "decisions", "changes")


@dataclass
class Topic:
    title: str
    issue: Issue | None = field(init=False)
    pattern: re.Pattern | None = field(init=False)
    needle: str = field(init=False)
    candidates: list = field(default_factory=list)

    def __post_init__(self):
        self.needle = self.title.strip().casefold()
        self.issue = issue_key(self.title)
        self.pattern = self.issue.pattern() if self.issue else None

    def location(self, text):
        if self.pattern:
            mark = self.pattern.search(text)
            return mark.span() if mark else None
        return _bounds(text, self.needle)

    def record(self, items):
        names = [t for t in items if t["title"].strip().casefold() == self.needle]
        if len(names) == 1:
            return names[0], 0
        if not names and len(self.needle) >= 3:
            related = [t for t in items if self.needle in t["title"].casefold()]
            if len(related) == 1:
                return related[0], 1
        return None, 2


def ends_first(rows):
    """Rows already have descending source dates. Never treat an undated row as the first event."""
    known = [i for i, r in enumerate(rows) if r[0].get("meeting_date")]
    if len(known) < 3:
        return rows
    first = known[-1]
    return [rows[0], rows[first], *rows[1:first], *rows[first + 1 :]]


def ordered(pairs):
    arranged = []
    for score in sorted({v[1] for v in pairs}):
        arranged.extend(ends_first([item for item in pairs if item[1] == score]))
    return arranged


def supplement(store, db, workspace, project, topics, additional):
    needles = tuple(
        dict.fromkeys(v for t in topics for v in (t.issue.terms if t.issue else (t.needle,)))
    )
    maybe = possible_any(db, workspace, project, needles, {m["meeting_id"] for m in additional})
    for m in additional:
        if m["meeting_id"] not in maybe:
            continue
        doc = read_document(store, db, workspace, m["meeting_id"])
        items = None
        for topic in topics:
            if not any(topic.location(t["text"]) for t in doc["turns"]):
                continue
            priority = 0
            if not topic.issue:
                if items is None:
                    items = agenda(doc["turns"])
                _, priority = topic.record(items)
            topic.candidates.append((m, priority))
    ranked = [ordered(t.candidates) for t in topics]
    ids = set()
    for row in zip_longest(*ranked):
        for pair in row:
            if pair and len(ids) < HISTORICAL:
                ids.add(pair[0]["meeting_id"])
        if len(ids) == HISTORICAL:
            break
    return [m for m in additional if m["meeting_id"] in ids]


def quote(m, t, kind, position=None):
    body = window(t["text"], position)[0] if position else excerpt(t["text"], 320)
    return {
        **m,
        "ref": t["id"],
        "start": t["start"],
        "text": body,
        "speaker": t["speaker"],
        "edited": t["edited"],
        "kind": kind,
    }


def fields(meeting, topic, section, catalog):
    """Use the current structured fields. Never reinsert original text over a correction."""
    heading = catalog[section["ref"]]
    title = section["title"]
    rows = [
        quote(
            meeting, {**heading, "text": title, "speaker": None}, "heading", topic.location(title)
        )
    ]
    candidates = []
    if section["outcome"]:
        decision = section["outcome"][0]
        candidates.append((decision, "outcome"))
        later = next(
            (r for r in section["outcome"][1:] if r["refs"][0] in section["caveats"]), None
        )
        if later:
            candidates.append((later, "condition"))
    elif section["notes"]:
        candidates.append((section["notes"][0], "notes"))
    if section["pending"]:
        candidates.append(
            (section["pending"][0], "none_pending" if section["explicit_empty"] else "pending")
        )
    for item, kind in candidates:
        t = catalog[item["refs"][0]]
        row = quote(meeting, t, kind)
        # Agenda parsing consumes the corrected reading view. An apparent
        # speaker prefix can be part of the field ("API choice: ...").
        row["text"] = excerpt(item["text"], 320)
        if t["speaker"] and row["text"].startswith(t["speaker"]):
            row["speaker"] = None
        rows.append(row)
    hidden = sum(len(section[k]) for k in ("outcome", "pending", "notes")) - len(candidates)
    rows[0]["remaining_lines"] = hidden
    return rows


def reference_row(meeting, topic, rows):
    short = None
    for t in rows:
        for m in topic.pattern.finditer(t["text"]):
            if m[0].casefold().startswith(("https://", "http://")):
                return quote(meeting, t, "reference", m.span())
            if not short:
                short = quote(meeting, t, "reference_short", m.span())
    return short


def classify(doc):
    data = local_minutes(doc)
    out = {}
    for k in POINTS:
        for item in data[k]:
            for ref in item["refs"]:
                out[ref] = k
    return out


def evidence(store, db, workspace, request, meetings, core):
    explicit = bool(request.meeting_ids)
    enabled = bool(request.include_history and request.topics and not explicit)
    subjects = [Topic(value) for value in request.topics or ["上次会议与后续变化"]]
    more = (
        supplement(store, db, workspace, request.project_id, subjects, meetings[len(core) :])
        if enabled and len(meetings) > len(core)
        else []
    )
    historical = {m["meeting_id"] for m in more}
    selected = core + more
    reports = [[] for _ in subjects]
    for meeting in selected:
        mid = meeting["meeting_id"]
        turns = read_document(store, db, workspace, mid)
        rows = turns["turns"]
        categories = None
        sections = None
        for topic, hits in zip(subjects, reports, strict=True):
            if not request.topics:
                categories = classify(turns)
                chosen = [
                    t
                    for t in rows
                    if categories.get(t["id"]) in {"changes", "decisions", "questions", "risks"}
                ] or rows[:1]
                hits.append(
                    (
                        meeting,
                        0,
                        [quote(meeting, t, categories.get(t["id"], "excerpt")) for t in chosen[:4]],
                    )
                )
                continue
            if mid in historical and not any(m["meeting_id"] == mid for m, _ in topic.candidates):
                continue
            if topic.issue:
                if row := reference_row(meeting, topic, rows):
                    hits.append((meeting, 0, [row]))
                continue
            if sections is None:
                sections = agenda(rows)
            matched, grade = topic.record(sections)
            if matched:
                hits.append(
                    (meeting, grade, fields(meeting, topic, matched, {t["id"]: t for t in rows}))
                )
                continue
            positions = [(v, x) for v in rows if (x := topic.location(v["text"]))]
            if not positions:
                if mid in historical:
                    continue
                positions = [(t, None) for t in rank(topic.title, rows, 3)]
            if not positions:
                continue
            if categories is None:
                categories = classify(turns)
            group = [
                quote(meeting, t, categories.get(t["id"], "excerpt"), loc)
                for t, loc in positions[:3]
            ]
            hits.append((meeting, 2 if positions[0][1] else 3, group))
    topics = []
    for topic, groups in zip(subjects, reports, strict=True):
        view = ordered(groups) if request.topics else groups
        result = []
        for m, grade, passages in view:
            if request.topics and grade == 3 and view[0][1] < 3:
                continue
            if len(result) + len(passages) > MAX_EVIDENCE:
                if not request.topics:
                    result.extend(passages[: MAX_EVIDENCE - len(result)])
                break
            for hit in passages:
                if m["meeting_id"] in historical:
                    hit["historical"] = True
            result.extend(passages)
        if topic.issue:
            dated = [v for v in result if v["meeting_date"]]
            if len(dated) > 1 and dated[0]["meeting_date"] != min(v["meeting_date"] for v in dated):
                dated[0]["when"] = "latest"
                min(dated, key=lambda v: v["meeting_date"])["when"] = "earliest"
        included = sum(m["meeting_id"] in historical for m, _ in topic.candidates)
        more_records = (
            max(0, len(groups) - len(result)) + len(topic.candidates) - included
            if topic.issue
            else 0
        )
        topics.append(
            {
                "title": topic.title,
                "evidence": result,
                "total_matches": sum(len(g) for _, _, g in groups),
                "direct_only": bool(topic.issue),
                "related_only": bool(view and view[0][1] == 3),
                "shown_meetings": len({v["meeting_id"] for v in result}),
                "history_matches": len(topic.candidates),
                "history_read": included,
                "more_records": more_records,
            }
        )
    info = {
        "explicit": explicit,
        "supplement": enabled,
        "core": len(core),
        "scanned": len(meetings) if enabled else len(core),
        "historical": [m["meeting_id"] for m in more],
    }
    return selected, topics, info
