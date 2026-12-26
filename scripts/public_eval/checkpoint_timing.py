"""Local diagnostic only. Compare independent checkouts with the same scripted FX05 workflow."""

import argparse
import json
import statistics
import time
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from meeting_agent import __version__
from meeting_agent.schemas import ApprovalRequest, MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow
from scripts.refactor_recovery_probe import RecoveryModel, fixture


def run(n):
    sample = fixture("FX05")
    times = []
    with TemporaryDirectory(prefix="meeting-commit-") as root:
        path = Path(root)
        store = Store(path / "business.sqlite")
        graph = Workflow(
            store, RecoveryModel(directory=path), path / "checkpoints.sqlite", refactor_enabled=True
        )
        try:
            for i in range(n + 1):
                meeting = store.create_meeting(
                    "local",
                    MeetingInput(
                        title=sample["title"],
                        transcript=sample["source_text"],
                        meeting_date=date.fromisoformat(sample["meeting_datetime"][:10]),
                        meeting_timezone=sample["meeting_timezone"],
                    ),
                )
                start = time.perf_counter_ns()
                run = graph.start(
                    "local",
                    RunRequest(
                        meeting_id=meeting["meeting_id"],
                        question=sample["queries"][0],
                        mode="actions",
                        idempotency_key=f"recovery-test-{i}",
                    ),
                )
                if run["status"] != "awaiting_approval":
                    raise ValueError("approval missing")
                mid = time.perf_counter_ns()
                proposal = store.get_proposal("local", run["run_id"])
                approved = graph.resume(
                    "local",
                    run["run_id"],
                    ApprovalRequest(
                        decision="approve",
                        proposal_hash=proposal["proposal_hash"],
                        revision=proposal["revision"],
                    ),
                    actor_id="local",
                )
                end = time.perf_counter_ns()
                if (
                    approved["status"] != "completed"
                    or sum(t["run_id"] == run["run_id"] for t in store.list_tasks("local")) != 1
                ):
                    raise ValueError("unexpected commit")
                if i:
                    times.append([(mid - start) / 1e6, (end - mid) / 1e6, (end - start) / 1e6])
        finally:
            graph.close()
            store.close()
    return {
        "version": __version__,
        "trials": n,
        "median_ms": {
            name: round(statistics.median(values), 2)
            for name, values in zip(
                ["start", "approve", "combined"], zip(*times, strict=True), strict=True
            )
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--trials", type=int, default=20)
    n = p.parse_args().trials
    if not 1 <= n <= 500:
        raise ValueError("use 1 to 500 trials")
    print(json.dumps(run(n)))
