"""Run the opt-in workflow through real CLI processes using a synthetic fixture.

Usage: .venv/bin/python scripts/refactor_demo.py [--data-dir /tmp/refactor-demo]
No real model or external task system is used. A supplied data directory is retained.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def run_demo(directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    for name in list(environment):
        if name.startswith(("AGENT_", "DEEPSEEK_", "MIMO_", "JEV_", "CODEX_", "OPENAI_")):
            environment.pop(name)
    environment.update({"PYTHONPATH": str(ROOT / "src"), "HARNESS_PROVIDER": "fake",
                        "AGENT_REFACTOR_ENABLED": "true", "AGENT_DATA_DIR": str(directory / "db")})

    def command(*arguments):
        process = subprocess.run([sys.executable, "-m", "meeting_agent.cli", *arguments],
                                 env=environment, cwd=directory, check=False,
                                 capture_output=True, text=True, timeout=60)
        if process.returncode:
            raise RuntimeError(f"CLI command failed: {arguments[0]} (exit {process.returncode})")
        return json.loads(process.stdout)

    source = directory / "synthetic-meeting.json"
    source.write_text(json.dumps({
        "title": "离线版本化审批演示", "meeting_date": "2026-10-07",
        "transcript": "[10:00] 主持人：行动：整理测试记录；负责人：小王；截止：10月16日。",
    }, ensure_ascii=False), encoding="utf-8")
    meeting = command("ingest", str(source))
    question = command("run", meeting["meeting_id"], "谁整理测试记录？", "--fake")
    run = command("run", meeting["meeting_id"], "整理全部行动项", "--actions", "--scope", "full", "--fake")
    if run["status"] != "awaiting_approval":
        raise RuntimeError(f"full action run did not produce a proposal: {run['status']}")
    proposal = command("proposal", run["run_id"])
    edit_file = directory / "edit-request.json"
    edit_file.write_text(json.dumps({
        "base_revision": proposal["revision"], "base_hash": proposal["proposal_hash"],
        "patches": {proposal["actions"][0]["item_id"]: {"owner": "陈晨"}},
        "reason": "合成会后排班调整", "idempotency_key": f"demo-edit-{run['run_id']}",
    }, ensure_ascii=False), encoding="utf-8")
    command("edit-proposal", run["run_id"], str(edit_file))
    current = command("proposal", run["run_id"])
    approve_args = ("approve", run["run_id"], current["proposal_hash"], "--revision", str(current["revision"]))
    approved = command(*approve_args)
    repeated = command(*approve_args)
    tasks = command("tasks")
    run_tasks = [task for task in tasks if task["run_id"] == run["run_id"]]
    history = command("proposal", run["run_id"], "--history")
    success = (question["status"] == approved["status"] == repeated["status"] == "completed"
               and len(run_tasks) == 1 and len(history) == 2)
    return {"validation": "offline CLI processes + SQLite; real model not run", "success": success,
            "qa_status": question["status"], "run_id": run["run_id"],
            "proposal_revision": current["revision"], "history_versions": len(history),
            "task_ids": [task["task_id"] for task in run_tasks], "coverage": run["result"].get("coverage")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="Retain demo files and databases here (otherwise temporary).")
    arguments = parser.parse_args()
    if arguments.data_dir:
        result = run_demo(arguments.data_dir.resolve())
    else:
        with TemporaryDirectory(prefix="meeting-agent-refactor-") as directory:
            result = run_demo(Path(directory))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
