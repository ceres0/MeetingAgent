"""Literal, explicitly selected transcript corrections. Positions use Unicode code points."""

import json
import re
from collections import defaultdict

from pydantic import Field, field_validator, model_validator

from meeting_agent.schemas import ExactText, StrictModel
from meeting_agent.storage import Conflict, _hash

PAGE = 24
MAX_SELECTED = 50
MAX_LENGTH = 2000
_PROTECTED = re.compile(
    r"(?:[a-z][a-z0-9+.-]{0,15}://|www\.)[^\s<>()，。；！？、【】“”]+"
    r"|[a-z0-9_+.%'-]{1,64}@[a-z0-9-]+(?:\.[a-z0-9-]+)+",
    re.I | re.ASCII,
)


class TermQuery(StrictModel):
    source: ExactText = Field(min_length=1, max_length=80)
    replacement: ExactText = Field(min_length=1, max_length=80)
    case_sensitive: bool = Field(default=True, strict=True)
    part: int | None = Field(default=None, ge=0, strict=True)
    context: ExactText = Field(default="", max_length=80)

    @field_validator("source", "replacement", "context")
    @classmethod
    def literal(cls, v):
        if v != v.strip() or not v.isprintable():
            raise ValueError("use one complete phrase")
        return v

    @model_validator(mode="after")
    def changed(self):
        if self.source == self.replacement:
            raise ValueError("unchanged phrase")
        return self


class Spot(StrictModel):
    ref: str = Field(pattern=r"^t[1-9]\d{0,6}$")
    start: int = Field(ge=0, lt=MAX_LENGTH, strict=True)


class TermSelection(StrictModel):
    query: TermQuery
    preview_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    selected: list[Spot] = Field(min_length=1, max_length=MAX_SELECTED)


def _word(c):
    # Chinese text can touch an English acronym without separating spaces.
    return c == "_" or (c.isalnum() and not "\u3400" <= c <= "\u9fff")


def _attached(text, i, step):
    q = i + step
    if not 0 <= q < len(text):
        return False
    if _word(text[i]) and _word(text[q]):
        return True
    z = q + step
    if not 0 <= z < len(text):
        return False
    if text[q] in {"'", "’"} and text[i].isascii() and text[z].isascii():
        return text[i].isalpha() and text[z].isalpha()
    return text[q] in {".", ","} and text[i].isdecimal() and text[z].isdecimal()


class Finder:
    def __init__(self, query):
        self.query = query
        self.pattern = re.compile(re.escape(query.source), 0 if query.case_sensitive else re.I)

        self.context = (
            re.compile(re.escape(query.context), 0 if query.case_sensitive else re.I)
            if query.context
            else None
        )

    def positions(self, text):
        if self.context and not self.context.search(text):
            return
        protected = None
        offset = 0
        for match in self.pattern.finditer(text):
            start, end = match.span()
            if match[0] == self.query.replacement:
                continue
            if _attached(text, start, -1) or _attached(text, end - 1, 1):
                continue
            if protected is None:
                protected = [m.span() for m in _PROTECTED.finditer(text)]
            while offset < len(protected) and protected[offset][1] <= start:
                offset += 1
            reason = None
            if offset < len(protected) and protected[offset][0] < end:
                reason = "link"
            elif len(text) + len(self.query.replacement) - len(match[0]) > MAX_LENGTH:
                reason = "size"
            yield start, end, reason


def _preview_hash(doc, query):
    return _hash(
        ["terms-v1", doc["meeting_id"], doc["source_revision"], doc["revision"], query.model_dump()]
    )


def preview_terms(doc, query, skip=0):
    if query.part is not None and query.part >= len(doc["parts"]):
        raise ValueError("unknown file")
    search = Finder(query)
    places = []
    count = links = large = 0
    for turn in doc["turns"]:
        if query.part is not None and turn["part"] != query.part:
            continue
        for start, end, reason in search.positions(turn["text"]):
            if reason:
                links += int(reason == "link")
                large += int(reason == "size")
                continue
            if skip <= count < skip + PAGE:
                places.append({"ref": turn["id"], "start": start, "end": end})
            count += 1
    return {
        "places": places,
        "total": count,
        "skip": skip,
        "page_size": PAGE,
        "skipped_links": links,
        "skipped_size": large,
        "limit": MAX_SELECTED,
        "preview_hash": _preview_hash(doc, query),
    }


def selected_text(doc, choice):
    if choice.preview_hash != _preview_hash(doc, choice.query):
        raise Conflict("review the changed terms", "stale_preview")
    targets = defaultdict(set)
    for spot in choice.selected:
        if spot.start in targets[spot.ref]:
            raise ValueError("repeated location")
        targets[spot.ref].add(spot.start)
    search = Finder(choice.query)
    updates = {}
    for turn in doc["turns"]:
        ref = turn["id"]
        if ref not in targets or (
            choice.query.part is not None and choice.query.part != turn["part"]
        ):
            continue
        original = turn["text"]
        wanted = targets[ref]
        matches = [(a, b) for a, b, skip in search.positions(original) if not skip and a in wanted]
        if len(matches) != len(wanted):
            raise ValueError("position is not a match")
        out = []
        index = 0
        for start, end in matches:
            out.extend((original[index:start], choice.query.replacement))
            index = end
        value = "".join(out) + original[index:]
        if not value.strip() or value == original:
            raise ValueError("no change")
        if len(value) > MAX_LENGTH:
            raise Conflict("edited passage too long", "term_length")
        updates[ref] = value
    if updates.keys() != targets.keys():
        raise ValueError("invalid location")
    return updates


def term_payload(doc, edit):
    if edit.kind == "undo_terms":
        prior = next(
            (
                v
                for v in doc["changes"]
                if v["kind"] == "terms" and str(v["revision"]) == edit.target
            ),
            None,
        )
        if not prior or not prior["undoable"] or edit.value:
            raise Conflict("a selected passage changed", "term_group_changed")
        return prior["value"]
    if edit.target != "meeting":
        raise ValueError("unknown target")
    choice = TermSelection.model_validate_json(edit.value)
    updates = selected_text(doc, choice)
    return json.dumps(
        {
            "query": choice.query.model_dump(),
            "selected": [s.model_dump() for s in choice.selected],
            "updates": updates,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def text_overlays(edits):
    """Omit undone groups from replay, preserving all earlier text and manual edits."""
    rolled_back = {int(item["target"]) for item in edits if item["kind"] == "undo_terms"}
    values = {}
    latest = {}
    groups = {}
    for edit in edits:
        revision = edit["revision"]
        if edit["kind"] == "text":
            values["text", edit["target"]] = edit["value"]
            latest[edit["target"]] = revision
        elif edit["kind"] == "terms" and revision not in rolled_back:
            updates = json.loads(edit["value"])["updates"]
            groups[revision] = list(updates)
            for ref, value in updates.items():
                values["text", ref] = value
                latest[ref] = revision
    return values, {k for k, refs in groups.items() if all(latest[ref] == k for ref in refs)}


def history_item(item, undoable):
    if item["kind"] == "cue_review":
        return {**item, "value": "later" if item["value"] else "restore"}
    if item["kind"] == "terms":
        # The internal replay snapshots need not duplicate text in the browser.
        visible = json.loads(item["value"])
        del visible["updates"]
        return {
            **item,
            "value": json.dumps(visible, ensure_ascii=False),
            "undoable": item["revision"] in undoable,
        }
    if item["kind"] == "speakers":
        return {**item, "undoable": item["revision"] in undoable}
    return item
