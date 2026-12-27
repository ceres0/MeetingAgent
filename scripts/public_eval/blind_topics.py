"""New technical minutes: derive dates and literal labels independently of the application."""

import json
import re
from collections import defaultdict
from datetime import date

from meeting_agent.storage import Store
from meeting_agent.studio.api import SCHEMA
from scripts.public_eval.blind_sources import WORK, minutes
from scripts.public_eval.brief_topics import SPACE, insert
from scripts.public_eval.sources import digest

SERIES = ("pfcc", "ppsigs")
CORPUS = WORK / "topics"
WORD = re.compile(r"[一-鿿]{4,12}|(?<![a-zA-Z0-9._-])[A-Za-z][A-Za-z0-9_]{3,26}(?![a-zA-Z0-9._-])")
SKIP = re.compile(
    r"^(?:\s*#|\s*[-*]?\s*(?:参会|会议时间|会议地点|会议主持|会议形式|会议议程|会议记录|本期主持))|@|https?://|www\.|[\[\]{}]",
    re.I,
)
GENERIC = {
    "会议记录",
    "会议纪要",
    "会议议程",
    "上期回顾",
    "会议内容",
    "下次会议",
    "会议链接",
    "会议时间",
    "下次例会",
    "参会人员",
    "议题一",
    "议题二",
    "记录人",
    "会议主题",
    "会议总结",
    "活动介绍",
    "自我介绍",
    "会议安排",
    "参会同学",
    "more",
    "this",
    "that",
    "meeting",
    "minutes",
    "date",
    "agenda",
    "with",
    "from",
    "https",
    "github",
    "time",
}


def inventory():
    records = defaultdict(dict)
    words = defaultdict(set)
    for path, body in minutes("paddle"):
        team = path.split("/")[0]
        if team not in SERIES:
            continue
        day = date.fromisoformat(path.split("/")[-1][:10]).isoformat()
        if day in records[team] or len(re.findall("[一-鿿]", body)) < 100:
            raise ValueError("repeated date or insufficient text")
        records[team][day] = (digest(path), body)
        for row in body.splitlines():
            if not SKIP.search(row):
                words[team].update(
                    w.casefold() for w in WORD.findall(row) if w.casefold() not in GENERIC
                )
    return records, words


def probes(team, records, words):
    pool = defaultdict(list)
    texts = {day: text.casefold() for day, (_, text) in records[team].items()}
    other = next(v for v in SERIES if v != team)
    selected = set()
    # Prefer literal Chinese phrases and avoid repeated topical variants.
    for subject in sorted(
        words[team] | words[other], key=lambda s: (s.isascii(), digest(team + "-" + s))
    ):
        if any(subject in t or t in subject for t in selected):
            continue
        days = sorted(day for day, text in texts.items() if subject in text)
        if not days and subject in words[other]:
            kind = "absent"
        elif subject not in words[team] or len(days) > 0.4 * len(texts) or not days:
            continue
        else:
            kind = "repeat" if len(days) > 1 else "single"
        if len(pool[kind]) >= 48:
            continue
        selected.add(subject)
        pool[kind].append((digest(team + "|" + subject), subject, kind, days))
    return sorted(row for rows in pool.values() for row in rows)


def main():
    records, words = inventory()
    CORPUS.mkdir(parents=True, mode=0o700, exist_ok=False)
    store = Store(CORPUS / "public.sqlite")
    try:
        with store._connection() as db:
            db.executescript(SCHEMA)
        for team in SERIES:
            project = store.create_project(SPACE, team)["project_id"]
            mids = {}
            for day, (identifier, body) in sorted(records[team].items()):
                doc = insert(store, project, identifier, body, day)
                if doc["meeting_date"] != day:
                    raise ValueError("changed date")
                mids[day] = doc["meeting_id"]
            questions = probes(team, records, words)
            (CORPUS / (team + ".json")).write_text(
                json.dumps(
                    {"questions": questions, "project": project, "dates": mids}, ensure_ascii=False
                )
            )
            print(team, len(mids), len(questions), digest(json.dumps(questions)), flush=True)
    finally:
        store.close()


if __name__ == "__main__":
    main()
