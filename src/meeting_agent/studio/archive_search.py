"""Search corrected excerpts with a bounded response. No copy of the archive is persisted."""

import json

from meeting_agent.studio.transcript import read_document

PAGE = 40
WIDTH = 320


def _bounds(text, needle):
    folded = text.casefold()
    start = folded.find(needle)
    if start < 0:
        return None
    end = start + len(needle)
    if len(folded) == len(text):
        return start, end
    # Case folding may expand a character. Never highlight the next word by mistake.
    indices = [i for i, c in enumerate(text) for _ in c.casefold()]
    return indices[start], indices[end - 1] + 1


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


def possible(db, workspace, project, needle):
    # Unedited displayed turns are slices of the transcript. A speaker can also
    # live in a JSON annotation. Any edited document requires live verification,
    # including matches spanning the edge of a spelling correction.
    escaped = json.dumps(needle, ensure_ascii=False)[1:-1]
    rows = db.execute(
        """SELECT m.meeting_id,m.transcript,mm.segments,
           EXISTS(SELECT 1 FROM studio_edits e WHERE e.workspace_id=m.workspace_id
                  AND e.meeting_id=m.meeting_id AND e.kind NOT IN ('context','memo','bookmark')) AS changed
        FROM meetings AS m LEFT JOIN meeting_projects p USING(workspace_id,meeting_id)
        LEFT JOIN studio_library_flags f USING(workspace_id,meeting_id)
        LEFT JOIN meeting_metadata mm USING(workspace_id,meeting_id)
        WHERE m.workspace_id=? AND (? IS NULL OR p.project_id=?) AND coalesce(f.archived,0)=0""",
        (workspace, project, project),
    )
    return {
        r["meeting_id"]
        for r in rows
        if r["changed"]
        or needle in r["transcript"].casefold()
        or (r["segments"] and escaped in r["segments"].casefold())
    }


def relevant(doc, needle):
    # Text matches come before passages attributed to the named speaker.
    direct = []
    speakers = []
    for turn in doc["turns"]:
        where = _bounds(turn["text"], needle)
        if where:
            direct.append((turn, where))
            if len(direct) == 2:
                break
        elif len(speakers) < 2 and needle in (turn["speaker"] or "").casefold():
            speakers.append((turn, None))
    return (direct + speakers)[:2]


def exact_results(store, db, workspace, query, meetings, hit):
    needle = query.query.casefold()
    maybe = possible(db, workspace, query.project_id, needle)
    output = []
    matched = 0
    for m in meetings:
        mid = m["meeting_id"]
        title = needle in m["title"].casefold()
        found = []
        if mid in maybe:
            doc = read_document(store, db, workspace, mid)
            found = relevant(doc, needle)
        if not found and not title:
            continue
        if query.offset <= matched < query.offset + PAGE:
            quotes = []
            for t, location in found:
                item = hit(m, t)
                if location:
                    item["text"], item["highlight"] = window(t["text"], location)
                quotes.append(item)
            output.append({**m, "exact": True, "in_title": title, "hits": quotes})
        matched += 1
    return {
        "mode": "exact",
        "meetings": output,
        "total": len(meetings),
        "checked": len(meetings),
        "matched": matched,
        "offset": query.offset,
        "has_more": query.offset + PAGE < matched,
    }
