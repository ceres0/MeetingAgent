"""Read filing notices in imported minutes. They never authorize remote operations."""

import re
import unicodedata
from datetime import date

from meeting_agent.studio.sources import seconds

_ACTION = re.compile(r"^(?:action(?: item)?\s*[:：]|#action\b[:：]?)\s*(.+)", re.I)
_PREFIX = re.compile(r"^@?[A-Za-z0-9_.\[\]-]{1,64}[\s:：,]+(?:(?:to|will|shall)\s+)?(.+)", re.I)
_RECEIPT = re.compile(
    r"^Created (ACTION-\d{1,12}) - (.+?) \[on ([^\[\]]{1,100}?) - due (\d{4}-\d\d-\d\d)\][.]?$",
    re.I,
)
_STATE = re.compile(r"^(Closed|Re-?opened) (action-\d{1,12})\.?$", re.I)
_FAILURE = re.compile(r"^Error (?:creating an ACTION:|finding [\u0027\u0022])", re.I)


def without_locator(text):
    """Strip a trailing scribe locator from a displayed title, never the quote."""
    return re.sub(r"\s+\[recorded in https?://[^]\s]{1,350}#action\d+\]\s*$", "", text, flags=re.I)


def _notice(turn):
    if turn.get("edited"):
        return None
    speaker = (turn.get("speaker") or "").casefold()
    text = turn["text"].strip()
    if speaker == "trackbot":
        return text
    if not speaker and (m := re.match(r"^<trackbot>\s+(.+)$", text, re.I)):
        return m[1]
    return None


def _key(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _same_title(source, receipt):
    actor = _PREFIX.fullmatch(source)
    return bool(_key(source) == _key(receipt) or (actor and _key(actor[1]) == _key(receipt)))


def _actor_title(header):
    m = re.fullmatch(r"@?([\w.\[\]-]+)\s*[:,]?\s+(?:to\s+)?(.+)", header, re.I)
    return (m[1].casefold(), m[2]) if m else (None, None)


def _was_retry(failed, title, record):
    old, first = _actor_title(failed)
    new, second = _actor_title(title)
    if not old or not new or not first or first != second:
        return False
    identity = "".join(record["assignee"].casefold().split())
    return old == new or (old == identity and new in record["assignee"].casefold().split())


def filings(turns):
    """Only link matching, nearby events in the same recording.

    A bot may respond a few lines late. Do not jump across another assignment
    to find a convenient match. Lookups of older actions are never creations.
    """
    result = {}
    seen = {}
    pending = None
    failures = []
    for i, turn in enumerate(turns):
        body = _notice(turn)
        if body is None:
            if tag := _ACTION.match(turn["text"].strip()):
                pending = (i, turn, without_locator(tag[1]))
            continue
        if change := _STATE.fullmatch(body):
            row = seen.get((turn.get("part"), change[2].upper()))
            if row and row["state"] != "ambiguous":
                row["state"] = "closed" if change[1].lower() == "closed" else "reopened"
                row["refs"] = [row["refs"][0], turn["id"]]
            continue
        if not pending:
            continue
        idx, source, title = pending
        if turn.get("part") != source.get("part") or i - idx > 5:
            pending = None
            continue
        if turn.get("start") is not None and source.get("start") is not None:
            if not 0 <= turn["start"] - source["start"] <= 120:
                pending = None
                continue
        elif source.get("clock") and turn.get("clock"):
            source_clock, reply_clock = source["clock"], turn["clock"]
            if source_clock.count(":") == reply_clock.count(":") == 2:
                close = 0 <= seconds(reply_clock) - seconds(source_clock) <= 120
            else:
                # Clock-only labels such as 11:15 do not reliably distinguish
                # hours/minutes from minutes/seconds. Do not guess a delay.
                close = source_clock == reply_clock
            if not close:
                pending = None
                continue
        if _FAILURE.match(body):
            if idx + 1 == i:
                result[source["id"]] = {"state": "error", "refs": [turn["id"]]}
                failures = [*failures[-3:], pending]
            pending = None
            continue
        match = _RECEIPT.fullmatch(body)
        if not match:
            continue
        pending = None
        if not _same_title(title, match[2]):
            continue
        try:
            due = date.fromisoformat(match[4]).isoformat()
        except ValueError:
            continue
        canonical = match[1].upper()
        record = {
            "id": canonical,
            "assignee": match[3].strip(),
            "due": due,
            "state": "created",
            "refs": [turn["id"]],
        }
        key = (turn.get("part"), canonical)
        if key in seen:
            seen[key]["state"] = "ambiguous"
            record["state"] = "ambiguous"
        else:
            seen[key] = record
        if record["state"] == "created":
            for prior, failed, old in failures:
                if idx - prior > 10 or source.get("part") != failed.get("part"):
                    continue
                previous = result.get(failed["id"], {})
                if previous.get("state") == "error" and _was_retry(old, title, record):
                    previous.update(state="retried", target=source["id"])
                    record.setdefault("retry_refs", []).extend([failed["id"], *previous["refs"]])
        result[source["id"]] = record
    return result


def source_record(refs, records):
    targets = dict.fromkeys(records[r].get("target", r) for r in refs if r in records)
    rows = [records[r] for r in targets]
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]
    return {
        "state": "ambiguous",
        "refs": list(dict.fromkeys(ref for r in rows for ref in r["refs"]))[:5],
    }


def printed_names(turn):
    """Extra masking candidates only. Never establish identity from these strings."""
    body = _notice(turn) or turn["text"]
    written = re.match(
        r"^\s*[*# -]*(?:汇报人|报告人|纪要人|记录人|列席人员|参会人(?:员)?|presenter|reporter)\s*[*]*[：:]\s*[*]*\s*(.{1,500})$",
        body,
        re.I,
    )
    if written:
        for label in re.split(r"[,，、;；/|]|\s+(?:and|与|和|&)\s+", written[1], flags=re.I):
            proper = re.split(r"[（(〈<]", label.strip("* @"), maxsplit=1)[0].strip()
            if 2 <= len(proper) <= 80 and re.fullmatch(r"[\w' .·-]+", proper):
                yield proper
    for pattern in (
        r"\[on ([^\[\]\n]{2,100}?) - due \d{4}-\d\d-\d\d\]",
        r"^action-\d+ (?:-- )?(.{2,60}?) to .+ -- due ",
        r"^action-\d+:\s*(.{2,60}?) to .+ -- due ",
        r"^Error finding ['\"]([^'\"]{2,80})['\"]",
    ):
        if match := re.search(pattern, body, re.I):
            yield match[1].strip()
    if action := _ACTION.match(body):
        actors = re.match(
            r"^(@?[\w.-]+(?: (?:and|&) @?[\w.-]+)?)(?:\s*[:：]|\s+to\s)", action[1], re.I
        )
        if actors:
            for token in re.split(r" (?:and|&) ", actors[1], flags=re.I):
                if len(token.lstrip("@")) >= 2:
                    yield token.lstrip("@")
