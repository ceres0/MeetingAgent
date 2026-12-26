"""Search corrected excerpts with a bounded response. No copy of the archive is persisted."""

import json
import re

from meeting_agent.studio.issues import issue_key
from meeting_agent.studio.outcomes import complete_heading
from meeting_agent.studio.transcript import read_document

PAGE = 40
WIDTH = 320


IDENTIFIER = re.compile(r"(?:#\d+|[a-z]{1,20}[-_]\d+|v?\d+(?:\.\d+){0,5}[%‰]?)")


def _aligned(text, needle, start, end):
    if not IDENTIFIER.fullmatch(needle):
        return True
    left = text[start - 1 : start]
    right = text[end : end + 1]
    if any(c.isascii() and (c.isalnum() or c == "_") for c in (left, right)):
        return False
    if right == "." and text[end + 1 : end + 2].isdecimal():
        return False
    return not (left in (".", ",") and start >= 2 and text[start - 2].isdecimal())


def _bounds(text, needle):
    folded = text.casefold()
    start = folded.find(needle)
    if start < 0:
        return None
    # Case folding may expand one original code point into several. A partial
    # expansion is not a word on the page and cannot be highlighted.
    indices = (
        [i for i, c in enumerate(text) for _ in c.casefold()] if len(folded) != len(text) else None
    )
    while start >= 0:
        end = start + len(needle)
        if _aligned(folded, needle, start, end):
            if indices is None:
                return start, end
            a, b = indices[start], indices[end - 1] + 1
            if text[a:b].casefold() == needle:
                return a, b
        start = folded.find(needle, start + 1)
    return None


def window(text, location):
    """Keep the complete original spelling. Indices are Unicode code points in the excerpt."""
    start, end = location
    room = WIDTH - 2
    left = min(max(0, start - (room - end + start) // 2), max(0, len(text) - room))
    right = min(len(text), left + room)
    before = "…" if left else ""
    after = "…" if right < len(text) else ""
    return before + text[left:right] + after, {
        "start": start - left + len(before),
        "end": end - left + len(before),
    }


def possible(db, workspace, project, needle, eligible):
    identifier = issue_key(needle)
    return possible_any(
        db, workspace, project, identifier.terms if identifier else (needle,), eligible
    )


def _checker(words):
    if len(words) == 1:
        return lambda text: words[0] in text.casefold()

    def contains(text):
        folded = text.casefold()
        return any(v in folded for v in words)

    return contains


def possible_any(db, workspace, project, needles, eligible):
    # Every unedited visible turn is a source slice or an annotated speaker.
    # For changes the ledger stores complete overlay values, including the
    # entire corrected turn after grouped spelling edits. They are candidates
    # only: even an old value must pass the current-document check.
    check = _checker(needles)
    encoded = _checker([json.dumps(v, ensure_ascii=False)[1:-1] for v in needles])
    scope = """
        LEFT JOIN meeting_projects p USING(workspace_id,meeting_id)
        LEFT JOIN studio_library_flags f USING(workspace_id,meeting_id)
        WHERE m.workspace_id=? AND (? IS NULL OR p.project_id=?) AND coalesce(f.archived,0)=0"""
    params = (workspace, project, project)
    rows = db.execute(
        """SELECT m.meeting_id,m.transcript,mm.segments FROM meetings AS m
           LEFT JOIN meeting_metadata mm USING(workspace_id,meeting_id)"""
        + scope,
        params,
    )
    matches = {
        r["meeting_id"]
        for r in rows
        if r["meeting_id"] in eligible
        and (check(r["transcript"]) or (r["segments"] and encoded(r["segments"])))
    }
    changes = db.execute(
        """SELECT m.meeting_id,m.kind,m.value FROM studio_edits AS m"""
        + scope
        + " AND m.kind NOT IN ('context','memo','bookmark')",
        params,
    )
    for row in changes:
        mid = row["meeting_id"]
        if mid in eligible and mid not in matches:
            kind = row["kind"]
            if kind in {"alias", "text", "speaker"}:
                possible_hit = check(row["value"])
            elif kind in {"terms", "speakers"}:
                possible_hit = encoded(row["value"])
            else:
                # Unknown formats and reversals use full replay.
                possible_hit = True
            if possible_hit:
                matches.add(mid)
    return matches


def relevant(doc, needle):
    # Prefer a whole agenda heading to a passing mention. Preserve all meetings.
    if target := issue_key(needle):
        pattern = target.pattern()
        full = []
        short = []
        for t in doc["turns"]:
            found = list(pattern.finditer(t["text"]))
            if not found:
                continue
            url = next((m for m in found if m[0].lower().startswith(("https://", "http://"))), None)
            choices = full if url else short
            if len(choices) < 2:
                choices.append(
                    ({**t, "snapshot": doc["content_revision"]}, (url or found[0]).span())
                )
            if len(full) == 2:
                break
        return (full + short)[:2], False
    headings = []
    direct = []
    speakers = []
    for turn in doc["turns"]:
        where = _bounds(turn["text"], needle)
        if where:
            if complete_heading(turn["text"], needle):
                headings.append((turn, where))
                if len(headings) == 2:
                    break
            elif len(direct) < 2:
                direct.append((turn, where))
        elif len(speakers) < 2 and _bounds(turn["speaker"] or "", needle):
            speakers.append((turn, None))
    top = (headings + direct + speakers)[:2]
    return [({**t, "snapshot": doc["content_revision"]}, position) for t, position in top], bool(
        headings
    )


def display_matches(meeting, found, kind, hit, needle):
    quotes = []
    for t, location in found:
        item = hit(meeting, t)
        item["content_revision"] = t["snapshot"]
        if location:
            item["text"], item["highlight"] = window(t["text"], location)
            item["position"] = {"start": location[0], "end": location[1]}
        else:
            item["by_speaker"] = True
        quotes.append(item)
    identifier = issue_key(needle)
    title_hit = bool(
        identifier.pattern().search(meeting["title"])
        if identifier
        else _bounds(meeting["title"], needle)
    )
    return {
        **meeting,
        "exact": bool(found or title_hit),
        "in_title": title_hit,
        "kind": kind,
        "hits": quotes,
    }


def exact_results(store, db, workspace, query, meetings, hit):
    needle = query.query.casefold()
    identifier = issue_key(needle)
    pattern = identifier.pattern() if identifier else None
    maybe = (
        possible(db, workspace, query.project_id, needle, {v["meeting_id"] for v in meetings})
        if meetings
        else set()
    )
    groups = {"title": [], "topic": [], "mention": []}

    def verify(m):
        if m["meeting_id"] in maybe:
            return relevant(read_document(store, db, workspace, m["meeting_id"]), needle)
        return [], False

    for m in meetings:
        title = m["title"].casefold()
        found, heading = verify(m)
        if not found and not (pattern.search(title) if pattern else _bounds(title, needle)):
            continue
        kind = "title" if title == needle else "topic" if heading else "mention"
        group = groups[kind]
        # Retain only the lightweight identifier/title beyond the first 40
        # results per tier. Re-read deeper pages within this same transaction.
        ready = display_matches(m, found, kind, hit, needle) if len(group) < PAGE else None
        group.append((m, ready))
    output = []
    matched = 0
    for kind, group in groups.items():
        start = max(query.offset - matched, 0)
        for m, ready in group[start : start + PAGE - len(output)]:
            output.append(ready or display_matches(m, verify(m)[0], kind, hit, needle))
        matched += len(group)
    return {
        "mode": "exact",
        "reference": bool(identifier),
        "meetings": output,
        "total": len(meetings),
        "checked": len(meetings),
        "matched": matched,
        "offset": query.offset,
        "has_more": query.offset + PAGE < matched,
    }
