"""Offline public-only cross-meeting benchmark. Workspaces are distinct from app data."""

import json
import re
from collections import defaultdict

from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from meeting_agent.storage import Store
from meeting_agent.studio.api import SCHEMA
from scripts.public_eval.brief_issues import prepare as issues
from scripts.public_eval.brief_issues import prompt
from scripts.public_eval.brief_topics import SPACE
from scripts.public_eval.field_archive import HOME, PUBLIC, pinned
from scripts.public_eval.receipt_history import BASE, series
from scripts.public_eval.receipt_study import clean, read

WORK = HOME.parent / "inquiry-1227/archive"
CHANGE = re.compile(r"^(Closed|Re-?opened) action-(\d+)\.?$", re.I)


def tasks():
    groups = {}
    reference = json.loads((PUBLIC / "chronology.json").read_text())["final"]
    config = Settings(
        _env_file=None,
        data_dir=WORK / "notices",
        provider="fake",
        retrieval_mode="bm25",
        jev_mode="off",
        api_tokens={},
    )
    with TestClient(create_app(config, FakeModel(), offline=True)) as c:
        for group in ("i18n", "apa"):

            def observer(pid, simulated, group=group):
                rows = c.get(BASE + "/library").json()
                dates = {
                    m["meeting_id"]: m["meeting_date"]
                    for m in rows["meetings"]
                    if m["project_id"] == pid
                }
                starts = {
                    v["task_id"]: dates[v["meeting_id"]]
                    for v in rows["tasks"]
                    if v["project_id"] == pid
                }
                notes = defaultdict(list)
                for _, path in sorted(pinned(group), key=lambda x: x[1].name):
                    day = path.name[:10]
                    for kind, actor, line in read(path):
                        if (
                            kind == "bot"
                            and clean(actor) == "trackbot"
                            and (m := CHANGE.fullmatch(line))
                        ):
                            key = m[2]
                            if key in simulated and day > starts[simulated[key]]:
                                notes[key].append(
                                    [day, "closed" if m[1].lower() == "closed" else "reopened"]
                                )
                groups[group] = {
                    "pid": pid,
                    "meetings": len(dates),
                    "tasks": [
                        [num, tid, starts[tid], notes[num]]
                        for num, tid in sorted(simulated.items())
                    ],
                }

            report = series(c, group, observer=observer)
            if any(report[k] != reference[group][k] for k in ("selection", "observations")):
                raise ValueError("changed replay")
            print(group, len(groups[group]["tasks"]), flush=True)
    return groups


def topics():
    store = Store(WORK / "topics.sqlite")
    try:
        with store._connection() as db:
            db.executescript(SCHEMA)
        projects, gold, docs, inventory, signature = issues(store)
        print("topics", inventory, flush=True)
        return {
            "projects": projects,
            "inventory": inventory,
            "fingerprint": signature,
            "workspace": SPACE,
            "topics": {
                split: [
                    [group, prompt(ticket), mids] for (group, ticket), mids in sorted(rows.items())
                ]
                for split, rows in gold.items()
            },
            "documents": docs,
        }
    finally:
        store.close()


def main():
    WORK.mkdir(parents=True, exist_ok=False, mode=0o700)
    for name, fn in (("tasks", tasks), ("topics", topics)):
        (WORK / (name + ".json")).write_text(json.dumps(fn(), ensure_ascii=False))


if __name__ == "__main__":
    main()
