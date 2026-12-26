"""Separate agenda writers' action markers from recording software receipts.

The main assay strips all bot turns. A second strips the action label as well.
Only the integration assay receives filing events. All evaluation hints,
markup classes and outside-of-meeting recap lists stay outside the input.
"""

import argparse
import re
from collections import Counter
from html import unescape

from scripts.public_eval.field_archive import OUT, pinned
from scripts.public_eval.score import build, fingerprint, minutes
from scripts.public_eval.sources import Record, digest
from scripts.public_eval.summarize import write

_CITE = re.compile(r"^<cite[^>]*>(.*?)</cite>", re.S)
_MARK = re.compile(r"^action\s*:\s*", re.I)
_OWNER = re.compile(r"^@?([a-z0-9_.-]{1,60})(?::|,)?\s+(?:to\s+)?(.+)", re.I)
_RECORD = re.compile(r"Created (ACTION-\d+) - (.*?) \[on (.{1,100}?) - due (\d{4}-\d\d-\d\d)\]")


def plain(text):
    return " ".join(unescape(re.sub(r"<[^>]+>", "", text)).split())


def clean(value):
    return " ".join((value or "").casefold().split())


def read(path):
    text = path.read_text(encoding="utf-8")
    legacy = "<main" not in text
    if legacy:
        main = text.split('<div class="meeting">', 1)[1].split("</div>")[0]
    else:
        main = text.split("<main", 1)[1].split("</main>")[0]
    events = []
    for attr, body in re.findall(r"<p\s+([^>]*)>(.*?)</p>", main, re.S):
        if not (match := re.search(r"""class=["']?(\w+)""", attr)):
            continue
        kind = match[1]
        if kind not in {"irc", "phone", "bot", "action", "summary", "resolution"}:
            continue
        if legacy:
            body = re.sub(r"^\s*&lt;<cite>(.*?)</cite>&gt;", r"<cite>\1</cite>", body)
        cite = _CITE.match(body.strip())
        name = plain(cite[1]).strip("<>: ") if cite else None
        content = plain(body.strip()[cite.end() :] if cite else body)
        if legacy and name == "trackbot":
            kind = "bot"
        elif legacy and re.search(r"<strong>ACTION:</strong>", body):
            kind = "action"
        if content:
            events.append((kind, name, content))
    return events


def reference(events):
    for i, (kind, _, line) in enumerate(events):
        if kind != "action":
            continue
        line = re.sub(r"\s*\[recorded in https?://[^\]]+\]\s*$", "", line)
        heading = _OWNER.fullmatch(_MARK.sub("", line))
        nick, task = heading.groups() if heading else ("", "")
        receipt = error = None
        if i + 1 < len(events) and events[i + 1][0] == "bot":
            text = events[i + 1][2]
            receipt = _RECORD.search(text)
            error = "Error creating an ACTION" in text or "Error finding " in text
        paired = receipt and clean(receipt[2]) == clean(task)
        yield i, nick, task, receipt if paired else None, bool(error)


def prepare(path, split, mode):
    events = read(path)
    turns = []
    roles = []
    numbers = []
    for i, (kind, name, text) in enumerate(events):
        if mode != "full" and kind == "bot":
            continue
        if mode == "unmarked" and kind == "action":
            text = _MARK.sub("", text)
        if not text.strip():
            continue
        turns.append((name or None, text))
        roles.append(kind)
        numbers.append(i)
    r = Record("i18n", split, path.stem, path.stem, turns, date=path.stem[:10]).validate()
    return r, roles, numbers, list(reference(events))


def grade(doc, projection, roles, idxs, labels):
    result = minutes.local_minutes(doc)
    counts = Counter(meetings=1, turns=len(doc["turns"]), predictions=len(result["actions"]))
    source_map = {ref: idxs[pos] for ref, pos in projection.items()}
    review_sources = {
        source_map[c["ref"]] for c in result["review_cues"] + result.get("request_cues", [])
    }
    expected = {label[0] for label in labels}
    counts.update(reviewed=len(review_sources), review_match=len(expected & review_sources))

    for action in result["actions"]:
        if roles[projection[action["refs"][0]]] == "bot":
            counts["bot_origins"] += 1
    for i, nick, task, receipt, error in labels:
        rows = [a for a in result["actions"] if any(source_map[ref] == i for ref in a["refs"])]
        records = [a.get("source_record") or {} for a in rows]
        counts.update(marked=1, extracted=int(bool(rows)), many=int(len(rows) > 1))
        if nick:
            counts.update(
                parsed_owner=1,
                nick_match=int(any(clean(a["owner"]) == clean(nick) for a in rows)),
                exact_task=int(any(clean(a["text"]) == clean(task) for a in rows)),
            )
        if receipt:
            counts.update(
                pairs=1,
                paired_owner=int(any(clean(a["owner"]) == clean(nick) for a in rows)),
                paired_title=int(any(clean(a["text"]) == clean(receipt[2]) for a in rows)),
                id_match=int(any(v.get("id") == receipt[1] for v in records)),
                registered_person=int(
                    any(clean(v.get("assignee")) == clean(receipt[3]) for v in records)
                ),
                registered_date=int(any(v.get("due") == receipt[4] for v in records)),
                automatic_deadline=int(any(a.get("due_date") == receipt[4] for a in rows)),
            )
        if error:
            counts.update(
                errors=1, error_flagged=int(any(v.get("state") == "error" for v in records))
            )
    return counts


def assess(split, team="i18n"):
    out = {}
    keys = []
    for mode in ["human", "unmarked", "full"]:
        counts = Counter()
        for row, path in pinned(team, split):
            if team == "apa" and path.stem.startswith("2021-06-30"):
                continue
            if not read(path):
                if "class=action" in path.read_text(encoding="utf-8"):
                    raise ValueError("unread action annotation")
                counts["empty_files"] += 1
                keys.append([row["sha256"], mode, "empty"])
                continue
            r, roles, ids, labels = prepare(path, split, mode)
            doc, mapping = build(r)
            counts.update(grade(doc, mapping, roles, ids, labels))
            keys.append(
                [
                    row["sha256"],
                    mode,
                    digest(str(r.turns)),
                    digest(
                        str([(i, n, t, m.groups() if m else None, e) for i, n, t, m, e in labels])
                    ),
                ]
            )
        out[mode] = dict(counts)
    return {"code": fingerprint(), "signature": digest(str(keys)), "modes": out}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--splits", nargs="+", choices=["dev", "test", "later"], default=["dev"])
    p.add_argument("--frozen")
    p.add_argument("--team", choices=["i18n", "apa"], default="i18n")
    args = p.parse_args()
    code = fingerprint()
    if not re.fullmatch(r"[\w-]{1,50}", args.run) or (
        set(args.splits) != {"dev"} and args.frozen != code
    ):
        p.error("choose safe name and freeze before scoring")
    dest = OUT / args.run
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    for split in args.splits:
        data = assess(split, args.team)
        if data["code"] != code:
            raise ValueError("product changed during scoring")
        write(dest / f"{args.team}-{split}.json", data)
        print(split, data["modes"]["human"], flush=True)
