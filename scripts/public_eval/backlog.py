"""End-of-project observation versus the last twelve meetings. Simulated approvals, no updates."""

import argparse
import json
import re
import statistics
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from scripts.public_eval.field_archive import OUT, PUBLIC, pinned
from scripts.public_eval.receipt_history import BASE, post, series
from scripts.public_eval.receipt_study import clean, read

CHANGES = re.compile(r"^(Closed|Re-?opened) action-(\d+)\.?$", re.I)
TRIAL = OUT / "backlog"
GOLD = PUBLIC / "chronology.json"


def observe(c, project, group, simulated, inspect):
    library = c.get(BASE + "/library").json()
    catalog = {m["meeting_id"]: m for m in library["meetings"] if m["project_id"] == project}
    active = {
        t["task_id"]: t
        for t in library["tasks"]
        if t["project_id"] == project and t["status"] not in {"completed", "cancelled"}
    }
    recent = post(c, BASE + "/brief", {"project_id": project})
    selected = {m["meeting_id"] for m in recent["meetings"]}
    shown = {t["task_id"] for t in recent["tasks"]}
    earlier = {tid for tid, t in active.items() if t["meeting_id"] not in selected}
    if (
        set(active) - shown != earlier
        or len(selected) != 12
        or set(simulated.values()) != set(active)
    ):
        raise ValueError("task selection drift")
    notes = defaultdict(list)
    for _, path in sorted(pinned(group), key=lambda p: p[1].name):
        day = path.stem[:10]
        for kind, actor, body in read(path):
            if kind != "bot" or clean(actor) != "trackbot" or not (m := CHANGES.fullmatch(body)):
                continue
            tid = simulated.get(m[2])
            if not tid or day <= catalog[active[tid]["meeting_id"]]["meeting_date"]:
                continue
            status = "closed" if m[1].casefold() == "closed" else "reopened"
            notes[tid].append((day, status, "ACTION-" + m[2]))
    targets = {tid: notes[tid] for tid in earlier if tid in notes}
    count = Counter(
        meetings=len(catalog),
        active=len(active),
        recent=len(shown),
        older=len(earlier),
        later_notices=sum(map(len, notes.values())),
        tasks_with_notices=len(notes),
        early_with_notices=len(targets),
        early_no_notice=len(earlier) - len(targets),
        early_closed=sum(v[-1][1] == "closed" for v in targets.values()),
        early_reopened=sum(v[-1][1] == "reopened" for v in targets.values()),
        early_multiple=sum(len(v) > 1 for v in targets.values()),
        early_blocked=sum(active[k]["status"] == "blocked" for k in earlier),
        early_due=sum(bool(active[k].get("due_date")) for k in earlier),
    )
    if inspect:
        return {**count, **verify(c, project, catalog, earlier, targets, recent)}
    return dict(count)


def verify(c, project, catalog, earlier, targets, recent):
    if recent.get("earlier_open") != len(earlier):
        raise ValueError("missing earlier count")
    seen = set()
    docs = {}
    checks = Counter()
    elapsed = []
    expected_counters = None
    snapshot = None
    while True:
        start = time.perf_counter()
        records = post(
            c,
            BASE + "/task-review",
            {
                "project_id": project,
                "offset": len(seen),
                **({"snapshot": snapshot} if snapshot else {}),
            },
        )
        elapsed.append((time.perf_counter() - start) * 1000)
        snapshot = records.get("snapshot")
        if records.get("restarted"):
            raise ValueError("snapshot not stable")
        if expected_counters and expected_counters != records["counts"]:
            raise ValueError("counter changed")
        expected_counters = records["counts"]
        if not records["tasks"] or len(records["tasks"]) > 20:
            raise ValueError("page limit")
        checks.update(pages=1, first_page=len(records["tasks"]) if not seen else 0)
        for row in records["tasks"]:
            tid = row["task_id"]
            if tid in seen or tid not in earlier or row["version"] != 1:
                raise ValueError("invalid task")
            seen.add(tid)
            evidence = row["evidence"]
            if not evidence:
                continue
            if any(k in evidence for k in ("suggested", "preview_hash", "resolutions", "decision")):
                raise ValueError("action token in review")
            checks.update(shown=1)
            if tid not in targets:
                checks.update(other=1)
                continue
            latest = targets[tid][-1]
            mid = evidence["meeting_id"]
            if mid not in catalog:
                raise ValueError("wrong project")
            if mid not in docs:
                docs[mid] = c.get(BASE + "/meetings/" + mid).json()
            doc = docs[mid]
            if (doc["meeting_date"], evidence["kind"], evidence["number"]) != latest:
                checks.update(mismatch=1)
                continue
            ref = evidence["ref"]
            target = next(t for t in doc["turns"] if t["id"] == ref)
            marker = CHANGES.fullmatch(target["text"].removeprefix("<trackbot> ").strip())
            if not marker or "ACTION-" + marker[2] != latest[2]:
                raise ValueError("wrong position")
            checks.update(linked=1)
            lead = next(
                (
                    item
                    for item in doc["followups"]
                    if item["task_id"] == tid and item["ref"] == ref
                ),
                None,
            )
            checks.update(lead=int(bool(lead)), options=int(bool(lead and lead.get("resolutions"))))
        if not records["has_more"]:
            break
    if seen != earlier:
        raise ValueError("incomplete task set")
    checks.update(
        covered=len(seen),
        outside=len(earlier),
        documents=len(docs),
        first_ms=round(elapsed[0], 2),
        median_ms=round(statistics.median(elapsed), 2),
    )
    return {**checks, "filters": expected_counters}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", choices=["baseline", "queue", "release", "final"])
    args = p.parse_args()
    TRIAL.mkdir(exist_ok=True, parents=True, mode=0o700)
    out = TRIAL / (args.label + ".json")
    if out.exists():
        raise ValueError("previous replay")
    answer = {}
    reference = json.loads(GOLD.read_text("utf-8"))["final"]
    with tempfile.TemporaryDirectory() as directory:
        config = Settings(
            _env_file=None,
            data_dir=Path(directory),
            provider="fake",
            retrieval_mode="bm25",
            jev_mode="off",
            api_tokens={},
        )
        with TestClient(create_app(config, FakeModel(), offline=True)) as c:
            for group in ("i18n", "apa"):
                collected = {}

                def observer(pid, simulated, group=group, collected=collected):
                    collected.update(observe(c, pid, group, simulated, args.label != "baseline"))

                result = series(c, group, observer=observer)
                if any(result[k] != reference[group][k] for k in ("selection", "observations")):
                    raise ValueError("approval or observation drift")
                answer[group] = {**result, "backlog": collected}
                print(group, collected, flush=True)
    with out.open("x") as f:
        json.dump(answer, f, indent=2)


if __name__ == "__main__":
    main()
