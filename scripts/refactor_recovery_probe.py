"""Isolated L3 recovery probe: real graph/SQLite, scripted ModelPort, hard exits.

This is a test utility, not a production backup or fault-injection interface.
Only temporary synthetic databases should be passed to it. A crash wrapper
always calls the real operation first and exits only after that operation returns.
"""

import argparse
import inspect
import json
import os
import sqlite3
import time
from datetime import date
from pathlib import Path

from meeting_agent.provider import FakeModel, ModelError
from meeting_agent.schemas import ApprovalRequest, MeetingInput, RunRequest
from meeting_agent.storage import Conflict, Forbidden, Store
from meeting_agent.workflow import Workflow

ROOT = Path(__file__).resolve().parents[1]
CRASH_EXIT = 73


def write_json(path, value):
    with Path(path).open("w", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)
        output.flush()
        os.fsync(output.fileno())


def fixture(fixture_id):
    payload = json.loads((ROOT / "docs/refactor_plan/synthetic_meetings.json").read_text())
    return next(item for item in payload["meetings"] if item["id"] == fixture_id)


class RecoveryModel(FakeModel):
    """Controlled FX05 output only, with a citation from the actual model input."""

    # This custom adapter overrides complete; use the conservative third-party cap.
    supports_attempt_hook = False

    def __init__(self, *, crash_stage=None, fail_stage=None, directory=None):
        self.crash_stage = crash_stage
        self.fail_stage = fail_stage
        self.directory = directory

    def complete(self, stage, payload):
        if self.fail_stage == stage:
            raise ModelError("synthetic provider outage")
        if self.crash_stage == stage:
            write_json(self.directory / "crash.json", {
                "pid": os.getpid(), "boundary": "model_request_reserved", "stage": stage,
            })
            os._exit(CRASH_EXIT)
        if stage == "plan":
            return {"queries": ["小王 提交测试报告 下周五"], "rationale": "合成恢复验收"}, {
                "provider": "scripted", "requests": 1,
            }
        if stage == "draft":
            for chunk in payload.get("evidence", []):
                if "确定由小王在下周五前提交测试报告" in chunk["text"]:
                    quote = next(line for line in chunk["text"].splitlines()
                                 if "确定由小王在下周五前提交测试报告" in line)
                    if payload.get("semantic_contract"):
                        from meeting_agent.evidence_units import (
                            build_evidence_units,
                            resolve_model_draft,
                        )
                        units = build_evidence_units(payload["evidence"], max_unit_chars=400)
                        unit = next(item for item in units
                                    if "确定由小王在下周五前提交测试报告" in item["quote"])
                        action = {
                            "title": "提交测试报告", "owner": "小王", "due_date": "下周五",
                            "source_action_quote": "确定由小王在下周五前提交测试报告", "evidence_ids": [unit["unit_id"]],
                            "field_support": {field: {"origin": "meeting_explicit", "support": "supported",
                                "supporting_evidence_ids": [unit["unit_id"]]}
                                for field in ["title", "owner", "due_date"]},
                        }
                        return resolve_model_draft({"actions": [action]}, units), {
                            "provider": "scripted", "requests": 1,
                        }
                    return {"actions": [{
                        "title": "提交测试报告", "owner": "小王", "due_date": "下周五",
                        "citations": [{"chunk_id": chunk["chunk_id"], "quote": quote}],
                    }]}, {"provider": "scripted", "requests": 1}
            raise AssertionError("FX05 direct evidence was absent from draft input")
        return super().complete(stage, payload)


def crash_after(obj, method, directory):
    original = getattr(obj, method)

    def operation(*args, **kwargs):
        result = original(*args, **kwargs)
        write_json(directory / "crash.json", {
            "pid": os.getpid(), "boundary": method, "committed_result": result,
        })
        os._exit(CRASH_EXIT)

    setattr(obj, method, operation)


def snapshot(workflow, run_id):
    store = workflow.store
    state = workflow.graph.get_state(workflow._config("local", run_id))
    with sqlite3.connect(store.path) as connection:
        counts = {
            name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    return {
        "pid": os.getpid(), "run": store.get_run("local", run_id),
        "proposal": store.get_proposal("local", run_id),
        "tasks": store.list_tasks("local"), "events": store.list_events("local", run_id),
        "table_counts": counts, "checkpoint_next": list(state.next),
        "checkpoint_hash": state.values.get("proposal_hash"),
        "checkpoint_state_keys": sorted(state.values),
        "durable": store.get_refactor_run("local", run_id) if hasattr(store, "get_refactor_run") else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["start", "inspect", "retry", "approve", "edit", "forged-resume", "legacy-state"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--crash-after", choices=["save_proposal", "decide_proposal", "execute_proposal", "complete_operation"])
    parser.add_argument("--crash-model-stage", choices=["plan", "draft", "review"])
    parser.add_argument("--fail-model-stage", choices=["plan", "draft", "review"])
    parser.add_argument("--approval-hash")
    parser.add_argument("--revision", type=int)
    parser.add_argument("--barrier-path", type=Path)
    parser.add_argument("--max-model-calls", type=int)
    parser.add_argument("--slow-checkpoint", action="store_true",
                        help="Delay real checkpoint writes in this synthetic crash probe only.")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    store = Store(args.directory / "business.sqlite")
    model = RecoveryModel(crash_stage=args.crash_model_stage, fail_stage=args.fail_model_stage,
                          directory=args.directory)
    options = {"refactor_enabled": True} if "refactor_enabled" in inspect.signature(Workflow).parameters else {}
    if args.max_model_calls is not None:
        options["max_model_calls"] = args.max_model_calls
    if args.slow_checkpoint:
        from langgraph.checkpoint.sqlite import SqliteSaver

        original_put = SqliteSaver.put

        def slow_put(self, *positional, **named):
            (args.directory / "checkpoint-started").touch()
            time.sleep(0.35)
            result = original_put(self, *positional, **named)
            (args.directory / "checkpoint-persisted").touch()
            return result

        SqliteSaver.put = slow_put
    workflow = Workflow(store, model, args.directory / "checkpoints.sqlite", **options)
    if args.crash_after:
        crash_after(store, args.crash_after, args.directory)
        if args.crash_after == "save_proposal" and hasattr(store, "save_versioned_proposal"):
            crash_after(store, "save_versioned_proposal", args.directory)
    try:
        forged_error = None
        if args.barrier_path:
            args.barrier_path.mkdir(parents=True, exist_ok=True)
            (args.barrier_path / f"{args.operation}.ready").touch()
            deadline = time.monotonic() + 15
            while len(list(args.barrier_path.glob("*.ready"))) < 2:
                if time.monotonic() >= deadline:
                    raise TimeoutError("synthetic concurrency barrier was not reached")
                time.sleep(0.01)
        if args.operation == "start":
            sample = fixture("FX05")
            meeting = store.create_meeting("local", MeetingInput(
                title=sample["title"], transcript=sample["source_text"],
                meeting_date=date.fromisoformat(sample["meeting_datetime"][:10]),
                **({"meeting_timezone": sample["meeting_timezone"]}
                   if "meeting_timezone" in MeetingInput.model_fields else {}),
            ))
            # The fixed key lets the supervisor locate a run after os._exit.
            run = workflow.start("local", RunRequest(
                meeting_id=meeting["meeting_id"], question=sample["queries"][0],
                mode="actions", idempotency_key="recovery-fx05",
            ))
            run_id = run["run_id"]
        else:
            with sqlite3.connect(store.path) as connection:
                run_id = connection.execute(
                    "SELECT run_id FROM runs WHERE workspace_id='local' AND idempotency_key='recovery-fx05'"
                ).fetchone()[0]
            if args.operation == "retry":
                kwargs = {"actor_id": "local"} if "actor_id" in inspect.signature(workflow.retry).parameters else {}
                workflow.retry("local", run_id, **kwargs)
            elif args.operation == "approve":
                proposal = store.get_proposal("local", run_id)
                payload = {"proposal_hash": args.approval_hash or proposal["proposal_hash"],
                           "decision": "approve"}
                if "revision" in ApprovalRequest.model_fields:
                    payload["revision"] = args.revision or proposal.get("revision")
                kwargs = {"actor_id": "local"} if "actor_id" in inspect.signature(workflow.resume).parameters else {}
                workflow.resume("local", run_id, ApprovalRequest(**payload), **kwargs)
            elif args.operation == "edit":
                proposal = store.get_proposal("local", run_id)
                sample = fixture("FX05")
                store.edit_proposal(
                    "local", run_id, base_revision=proposal["revision"],
                    base_hash=proposal["proposal_hash"],
                    patches={proposal["actions"][0]["item_id"]: {"owner": sample["human_revision_example"]["owner"]}},
                    reason=sample["human_revision_example"]["reason"],
                    idempotency_key="recovery-edit-fx05", actor_id="local",
                )
            elif args.operation == "forged-resume":
                from langgraph.types import Command

                proposal = store.get_proposal("local", run_id)
                try:
                    workflow.graph.invoke(Command(resume={
                        "decision": "approve", "proposal_hash": proposal["proposal_hash"],
                        "approved_by": "forged-client", "actions": [{"owner": "伪造负责人"}],
                    }), config=workflow._config("local", run_id))
                except Exception as exc:
                    forged_error = type(exc).__name__
            elif args.operation == "legacy-state":
                # Deliberately write an old-style flag into the real checkpoint.
                # The business revision must still prevent legacy execution bypass.
                workflow.graph.update_state(workflow._config("local", run_id), {"refactor": False})
        result = snapshot(workflow, run_id)
        if args.operation == "forged-resume":
            result["forged_error"] = forged_error
        print(json.dumps(result, ensure_ascii=False))
    except (Conflict, Forbidden) as exc:
        print(json.dumps({"pid": os.getpid(), "error": type(exc).__name__, "message": str(exc)}))
        return 2
    finally:
        workflow.close()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
