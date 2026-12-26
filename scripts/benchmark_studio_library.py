"""Measure read amplification for the two library screens on the same synthetic database."""

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from meeting_agent import __version__
from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from meeting_agent.schemas import MeetingInput
from meeting_agent.studio.actions import Confirmation, Plan, confirm_tasks, preview_tasks
from meeting_agent.studio.transcript import sample_input

LEGACY = ["/v1/product/projects", "/v1/product/meetings", "/v1/product/tasks", "/v1/product/config"]
STUDIO = ["/v1/studio/library"]


def seed(store, count):
    content = json.loads(sample_input()["parts"][0]["content"])["turns"]
    body = "\n".join(turn["speaker"] + "：" + turn["text"] for turn in content)
    projects = [store.create_project("local", n)["project_id"] for n in ("设计", "发布", "测试")]
    for i in range(count):
        doc = store.create_meeting(
            "local",
            MeetingInput(
                title=f"合成示例 {i + 1}",
                meeting_date="2026-12-23",
                meeting_timezone="Asia/Shanghai",
                transcript=body,
            ),
        )
        mid = doc["meeting_id"]
        store.attach_meeting("local", projects[i % 3], mid)
        plan = Plan(
            base_revision=0,
            source_revision=doc["source_revision"],
            items=[
                {
                    "refs": ["t7"],
                    "title": "整理灰度用户清单",
                    "owner": "周航",
                    "due_date": "2026-12-24",
                },
            ],
        )
        preview = preview_tasks(store, "local", mid, plan, "local-api")
        result = confirm_tasks(
            store,
            "local",
            mid,
            Confirmation(
                **plan.model_dump(), decision="approve", preview_hash=preview["preview_hash"]
            ),
            "local-api",
        )
        for index, status in enumerate(("in_progress", "blocked", "open")):
            changes = {"status": status}
            if status == "blocked":
                changes["blocked_reason"] = "等待反馈"
            store.update_task_progress(
                "local",
                result["task_ids"][0],
                base_version=index + 1,
                patch=changes,
                reason="合成状态变更",
                actor_id="local-api",
                idempotency_key=str(index),
            )


def measure(client, paths, repeats):
    store = client.app.state.store
    original = store._connect
    counts = []
    sizes = []
    durations = []
    sql = 0

    def count(query):
        nonlocal sql
        if query.lstrip().upper().startswith(("SELECT", "WITH")):
            sql += 1

    def connect():
        db = original()
        db.set_trace_callback(count)
        return db

    with patch.object(store, "_connect", connect):
        for index in range(repeats + 1):
            sql = 0
            start = time.perf_counter()
            responses = [client.get(url) for url in paths]
            stop = time.perf_counter()
            for r in responses:
                r.raise_for_status()
            data = [r.json() for r in responses]
            if index:
                counts.append(sql)
                sizes.append(sum(len(r.content) for r in responses))
                durations.append(round((stop - start) * 1000, 2))
    projects, meetings, tasks = (
        data[:3] if len(data) > 1 else [data[0][k] for k in ("projects", "meetings", "tasks")]
    )
    projection = (
        sorted((p["project_id"], p["name"]) for p in projects),
        sorted((m["meeting_id"], m["project_id"], m["title"], m["meeting_date"]) for m in meetings),
        sorted((t["task_id"], t["title"], t["owner"], t["status"], t["due_date"]) for t in tasks),
    )
    return {
        "paths": paths,
        "read_statements": statistics.median(counts),
        "response_bytes": statistics.median(sizes),
        "median_ms": statistics.median(durations),
        "samples_ms": durations,
    }, projection


def benchmark(directory, count, repeats):
    settings = Settings(
        _env_file=None,
        data_dir=directory,
        provider="fake",
        retrieval_mode="bm25",
        jev_mode="off",
        api_tokens={},
    )
    app = create_app(settings, FakeModel(), offline=True)
    with TestClient(app) as client:
        seed(app.state.store, count)
        old, expected = measure(client, LEGACY, repeats)
        new, actual = measure(client, STUDIO, repeats)
        if expected != actual:
            raise AssertionError("essential list fields differ")
    return {
        "version": __version__,
        "method": "Same temporary SQLite database, FastAPI TestClient, sequential GETs, one warm-up per route set, no compression or rendering. Legacy browser normally parallelizes requests. Read counts exclude PRAGMAs.",
        "meetings": count,
        "projects": 3,
        "tasks": count,
        "updates_per_task": 3,
        "list_fields_equal": True,
        "legacy": old,
        "studio": new,
        "response_bytes_saved_pct": round(
            (1 - new["response_bytes"] / old["response_bytes"]) * 100, 2
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--meetings", type=int, default=30, choices=range(1, 201), metavar="1..200")
    parser.add_argument("--repeats", type=int, default=5, choices=range(1, 21), metavar="1..20")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="studio-read-") as directory:
        result = benchmark(Path(directory), args.meetings, args.repeats)
    report = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(report + "\n")
    print(report)


if __name__ == "__main__":
    main()
