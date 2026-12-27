"""Bounded, read-only evidence tools for one project snapshot.

The lexical prefilter can over-select old versions. A citation can only be
constructed from a current, corrected turn in the selected meeting set.
"""

import json
import re
from collections import defaultdict

from meeting_agent.studio.archive_search import _bounds, window
from meeting_agent.studio.issues import Issue, issue_key
from meeting_agent.studio.minutes import excerpt
from meeting_agent.studio.transcript import read_document

MAX_MEETINGS = 256
MAX_READS = 32
MAX_CHARS = 10_000_000
MAX_PROBE = 18_000_000
LINK = re.compile(
    r"(?<![a-z0-9_./@-])(?:https?://github\.com/([a-z0-9-]{1,39}/[-a-z0-9_.]{1,100})/(?:issues|pull)/|([a-z0-9-]{1,39}/[-a-z0-9_.]{1,100})#)([1-9][0-9]{0,10})(?![a-z0-9_])",
    re.ASCII | re.I,
)


def links(text):
    for match in LINK.finditer(text):
        key = (match[1] or match[2]).lower() + "#" + match[3]
        if issue_key(key):
            yield key


def key_of(issue: Issue):
    return f"{issue.slug}#{issue.number}"


def endpoints(rows):
    """Inspect latest and earliest first. Undated records never receive a date rank."""
    known = [m for m in rows if m["meeting_date"]]
    rest = [m for m in rows if not m["meeting_date"]]
    return ([known[0], known[-1], *known[1:-1]] if len(known) > 1 else known) + rest


class ReadingRoom:
    def __init__(self, store, db, workspace, meetings):
        self.store, self.db, self.workspace = store, db, workspace
        self.rows = meetings[:MAX_MEETINGS]
        self.scope = {r["meeting_id"]: r for r in self.rows}
        self.books = {}
        self.chars = 0
        self.passes = 0
        self.missing = set()
        self.index = None
        self.labels = None
        self.probe_chars = 0
        self.limits = set()
        if len(meetings) > MAX_MEETINGS:
            self.limits.add("scope")

    def read(self, mid):
        if mid not in self.scope:
            raise ValueError("meeting outside investigation")
        if mid in self.books:
            return self.books[mid]
        if mid in self.missing:
            return None
        if len(self.books) >= MAX_READS or self.chars >= MAX_CHARS:
            self.limits.add("documents")
            self.missing.add(mid)
            return None
        doc = read_document(self.store, self.db, self.workspace, mid)
        size = sum(len(t["text"]) for t in doc["turns"])
        if self.chars + size > MAX_CHARS:
            self.limits.add("documents")
            self.missing.add(mid)
            return None
        self.books[mid] = doc
        self.chars += size
        return doc

    def _prefilter(self):
        if self.index is not None:
            return self.index
        # No content cache across requests. Edited documents are always
        # re-read so a spelling correction cannot drop a relevant reference.
        self.index = {}
        if not self.scope:
            return self.index
        placeholders = ",".join("?" for _ in self.scope)
        query = f"""SELECT m.meeting_id,m.transcript,EXISTS(
                 SELECT 1 FROM studio_edits e WHERE e.meeting_id=m.meeting_id
                 AND e.workspace_id=m.workspace_id AND e.kind IN ('text','terms','undo_terms','alias','speaker','speakers','undo_speakers')
                 ) AS changed FROM meetings m
                 WHERE m.workspace_id=? AND m.meeting_id IN ({placeholders})
                 ORDER BY m.meeting_date DESC, m.created_at DESC,m.meeting_id"""
        for row in self.db.execute(query, (self.workspace, *self.scope)):
            if self.probe_chars + len(row["transcript"]) > MAX_PROBE:
                self.limits.add("index")
                break
            self.probe_chars += len(row["transcript"])
            self.index[row["meeting_id"]] = None if row["changed"] else row["transcript"].casefold()
        return self.index

    def _labels(self):
        """Separate metadata can name a speaker absent from the plain transcript."""
        if self.labels is not None:
            return self.labels
        self.labels = {}
        unchanged = [mid for mid, text in self._prefilter().items() if text is not None]
        if not unchanged:
            return self.labels
        marks = ",".join("?" for _ in unchanged)
        # Plain text and subtitle labels are already present in the transcript.
        # Older API records without an intake receipt can have separate speakers.
        query = f"""SELECT mm.meeting_id,mm.segments FROM meeting_metadata mm
            LEFT JOIN studio_sources s USING(workspace_id,meeting_id)
            WHERE mm.workspace_id=? AND mm.meeting_id IN ({marks})
            AND (s.parts IS NULL OR EXISTS (
                SELECT 1 FROM json_each(s.parts) p WHERE
                json_extract(p.value,'$.format') NOT IN ('text','srt','vtt')
            )) ORDER BY mm.meeting_id"""
        for mid, raw in self.db.execute(query, (self.workspace, *unchanged)):
            if self.probe_chars + len(raw) > MAX_PROBE:
                self.limits.add("index")
                break
            self.probe_chars += len(raw)
            self.labels[mid] = {
                v["speaker"].casefold() for v in json.loads(raw) if v.get("speaker")
            }
        return self.labels

    def candidates(self, terms, subset=None, *, include_labels=False):
        self.passes += 1
        text = self._prefilter()
        names = self._labels() if include_labels else {}
        words = tuple(dict.fromkeys(w.casefold() for w in terms if w))
        for m in self.rows if subset is None else subset:
            mid = m["meeting_id"]
            if mid in text and (
                text[mid] is None
                or any(w in text[mid] for w in words)
                or any(w in name for name in names.get(mid, ()) for w in words)
            ):
                yield m

    def estimate(self, issue, subset):
        # Ranking a prefix occurrence (e.g. #12 in #120) ahead of an
        # actual independent ticket wastes the last allowed tool call.
        text = self._prefilter()
        pattern = issue.pattern()
        return sum(
            1
            for m in self.candidates(issue.terms, subset)
            if text[m["meeting_id"]] is None or pattern.search(text[m["meeting_id"]])
        )

    def quote(self, mid, t, kind, where=None):
        doc = self.books[mid]
        return {
            **self.scope[mid],
            "ref": t["id"],
            "kind": kind,
            "edited": t["edited"],
            "content_revision": doc["content_revision"],
            "speaker": t.get("speaker"),
            "text": window(t["text"], where)[0] if where else excerpt(t["text"], 320),
        }

    def topic(self, subject, subset, *, discover=True, cap=12, exclude=""):
        """Return matching turns and outward references on the same turn only."""
        issue = issue_key(subject)
        needle = subject.casefold()
        pattern = issue.pattern() if issue else None
        primary = issue_key(exclude)
        exclude_pattern = primary.pattern() if primary else None
        pending = list(
            self.candidates(issue.terms if issue else (needle,), subset, include_labels=not issue)
        )
        matches = []
        outgoing = defaultdict(list)
        # With a single requested endpoint, keep looking in chronological
        # order after stale, edited and substring-only prefilter hits.
        for m in pending if cap == 1 else endpoints(pending):
            mid = m["meeting_id"]
            if not (doc := self.read(mid)):
                continue
            if exclude and any(
                exclude_pattern.search(v["text"])
                if exclude_pattern
                else _bounds(v["text"], exclude.casefold())
                for v in doc["turns"]
            ):
                continue
            first = None
            heading = None
            for t in doc["turns"]:
                if pattern:
                    hit = pattern.search(t["text"])
                    loc = hit.span() if hit else None
                else:
                    loc = _bounds(t["text"], needle)
                if loc is None:
                    # A line such as "分享环节：预览体验" may be a field, not a
                    # speaker. Return a locator, never the adjacent value or a task.
                    if not pattern and not heading and _bounds(t.get("speaker") or "", needle):
                        heading = self.quote(mid, t, "label")
                        heading["text"] = "仅行首标签匹配，请核对原文。"
                    continue
                quote = self.quote(mid, t, "mention", loc)
                if not first:
                    first = quote
                if discover:
                    for target in dict.fromkeys(links(t["text"])):
                        if (issue and target == key_of(issue)) or len(outgoing) >= 24:
                            continue
                        # Quote must visibly support both ends of the link.
                        if len(outgoing[target]) < 3:
                            # At most one complete cited turn. A shortened
                            # excerpt may cut the second identifier in half.
                            bridge = {**quote, "kind": "bridge"}
                            if target not in links(quote["text"]):
                                bridge["text"] = t["text"]
                            outgoing[target].append(bridge)
                if not discover:
                    break
            if first or heading:
                matches.append(first or heading)
            if len(matches) >= cap:
                break
        return matches, dict(outgoing)

    def boundaries(self, subject):
        """Only need two distinct dated meetings, not every intervening mention."""
        dated = [m for m in self.rows if m["meeting_date"]]
        latest, _ = self.topic(subject, dated, discover=False, cap=1)
        if not latest:
            return []
        # Keep all original filters on both passes. Reuse decoded documents.
        remaining = [m for m in reversed(dated) if m["meeting_date"] < latest[0]["meeting_date"]]
        first, _ = self.topic(subject, remaining, discover=False, cap=1)
        return latest + first
