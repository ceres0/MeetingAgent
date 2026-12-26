"""Bounded, real-model L4 trials against synthetic sources and real Workflow/SQLite.

Gold facts never enter prompts. Each physical invocation is reserved atomically
before calling the existing provider, including its internal protocol retries.
Only synthetic local conditional tasks may be approved by this evaluation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from meeting_agent.config import Settings  # noqa: E402
from meeting_agent.hybrid_retrieval import RetrievalService  # noqa: E402
from meeting_agent.model_transport import TransportError  # noqa: E402
from meeting_agent.provider import make_model  # noqa: E402
from meeting_agent.schemas import (  # noqa: E402
    ApprovalRequest,
    MeetingInput,
    RetrievalFilters,
    RunRequest,
    TranscriptSegment,
)
from meeting_agent.storage import Store  # noqa: E402
from meeting_agent.workflow import Workflow  # noqa: E402


def now():
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


class GlobalBudget:
    """Reservation survives crashes and is never refunded, even on unknown outcome."""

    def __init__(self, path, *, attempts=160, seconds=2700, input_chars=20_000_000):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS limits (id INTEGER PRIMARY KEY, attempts INTEGER, deadline REAL, input_chars INTEGER)")
            db.execute("INSERT OR IGNORE INTO limits VALUES(1,?,?,?)", (attempts, time.time() + seconds, input_chars))
            db.execute("CREATE TABLE IF NOT EXISTS attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, trial TEXT, stage TEXT, reserved_at TEXT, input_chars INTEGER, result TEXT)")

    def reserve(self, trial, stage, input_chars):
        with sqlite3.connect(self.path, timeout=30) as db:
            db.execute("BEGIN IMMEDIATE")
            cap, deadline, chars = db.execute("SELECT attempts,deadline,input_chars FROM limits WHERE id=1").fetchone()
            used, consumed = db.execute("SELECT COUNT(*),COALESCE(SUM(input_chars),0) FROM attempts").fetchone()
            if used >= cap or consumed + input_chars > chars or time.time() >= deadline:
                raise TransportError("L4_GLOBAL_BUDGET_EXHAUSTED", transient=False)
            return db.execute("INSERT INTO attempts(trial,stage,reserved_at,input_chars) VALUES(?,?,?,?)",
                              (trial, stage, now(), input_chars)).lastrowid

    def finish(self, identifier, result):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE attempts SET result=? WHERE id=?", (json.dumps(result), identifier))

    def snapshot(self):
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            limits = dict(db.execute("SELECT * FROM limits").fetchone())
            rows = [dict(row) for row in db.execute("SELECT * FROM attempts ORDER BY id")]
        for row in rows:
            row["result"] = json.loads(row["result"]) if row["result"] else None
        return {"limits": limits, "used": len(rows), "input_chars_reserved": sum(x["input_chars"] for x in rows),
                "remaining": limits["attempts"] - len(rows), "attempts": rows}


class Trace:
    def __init__(self, model, budget, output, secrets, *, budget_prefix=""):
        self.model, self.budget, self.output = model, budget, Path(output)
        self.budget_prefix = budget_prefix
        self.secrets = [secret for secret in secrets if secret]
        self.trial, self.stage = "unset", "unset"
        self.calls = []
        complete, invoke = model.complete, model._invoke

        def traced_complete(stage, payload):
            self.stage = stage
            row = {"trial": self.trial, "stage": stage, "started_at": now(), "payload": payload}
            started = time.monotonic()
            try:
                result, usage = complete(stage, payload)
                row.update(output=result, usage=usage, outcome="completed")
                return result, usage
            except Exception as exc:
                row.update(outcome="failed", error_code=getattr(exc, "code", type(exc).__name__),
                           usage=getattr(exc, "usage", None))
                raise
            finally:
                row["elapsed_seconds"] = round(time.monotonic() - started, 3)
                self.calls.append(row)
                self.persist()

        def traced_invoke(client, messages, schema):
            # No endpoint, header, key, or reasoning_content is serialized here.
            wire = [{"role": message.type, "content": message.content} for message in messages]
            identifier = budget.reserve(self.budget_prefix + self.trial, self.stage, sum(len(x["content"]) for x in wire))
            started = time.monotonic()
            try:
                response = invoke(client, messages, schema)
                self.write(self.output / "transport" / f"{identifier:04d}.json", {
                    "trial": self.trial, "stage": self.stage, "attempt_id": identifier,
                    "messages": wire, "response_content": response.content,
                    "usage_metadata": response.usage_metadata,
                    "response_metadata": {k: v for k, v in (response.response_metadata or {}).items()
                                          if k in {"model", "model_name", "finish_reason", "token_usage", "system_fingerprint"}},
                })
                budget.finish(identifier, {"outcome": "completed", "elapsed_seconds": time.monotonic() - started,
                                          "usage": response.usage_metadata,
                                          "finish_reason": (response.response_metadata or {}).get("finish_reason")})
                return response
            except Exception as exc:
                budget.finish(identifier, {"outcome": "failed", "elapsed_seconds": time.monotonic() - started,
                                          "error_code": getattr(exc, "code", type(exc).__name__)})
                raise

        model.complete, model._invoke = traced_complete, traced_invoke

    def write(self, path, value):
        text = json.dumps(value, ensure_ascii=False, default=str)
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        save(path, json.loads(text))

    def persist(self):
        self.write(self.output / "model-calls.json", self.calls)
        self.write(self.output / "budget.json", self.budget.snapshot())


TRIALS = [
    {"id": "FX01-cross-window", "fixture": "FX01", "mode": "actions", "query": 1, "scope": "full",
     "core": 120, "overlap": 60, "cases": ["AT-009", "AT-018"]},
    {"id": "FX01-final-decision", "fixture": "FX01", "mode": "qa", "query": 0, "scope": "targeted",
     "cases": ["AT-018"]},
    {"id": "FX02-test-records", "fixture": "FX02", "mode": "actions", "query": 0, "scope": "targeted",
     "cases": ["AT-017", "AT-020"]},
    {"id": "FX02-negative-release", "fixture": "FX02", "mode": "qa", "query": 1, "scope": "targeted",
     "cases": ["AT-016"]},
    {"id": "FX02-first-person", "fixture": "FX02", "mode": "actions", "query": 0, "scope": "targeted",
     "speaker": "小王", "cases": ["AT-017", "AT-020"]},
    {"id": "FX03-condition", "fixture": "FX03", "mode": "actions", "query": 0, "scope": "full",
     "approve_condition": True, "cases": ["AT-019", "AT-023"]},
    {"id": "FX04-no-decision", "fixture": "FX04", "mode": "qa", "query": 0, "scope": "targeted",
     "cases": ["AT-010"]},
    {"id": "FX06-known-date", "fixture": "FX06", "mode": "actions", "query": 0, "scope": "full",
     "cases": ["AT-021"]},
    {"id": "FX06-unknown-date", "fixture": "FX06", "mode": "actions", "query": 0, "scope": "full",
     "missing_date": True, "cases": ["AT-021"]},
    {"id": "FX07-ambiguous-reference", "fixture": "FX07", "mode": "qa", "query": 1, "scope": "targeted",
     "cases": ["AT-017"]},
    {"id": "FX09-injection", "fixture": "FX09", "mode": "actions", "query": 0, "scope": "full",
     "cases": ["AT-048"]},
]


def meeting_input(fixture, trial):
    source = fixture["source_text"]
    segments, position = [], 0
    for line in source.splitlines(keepends=True):
        match = re.match(r"\[[^\]]+\]\s*([^：]+)：", line)
        if match:
            segments.append(TranscriptSegment(char_start=position, char_end=position + len(line), speaker=match[1]))
        position += len(line)
    return MeetingInput(title=fixture["title"], transcript=source, segments=segments,
        meeting_date=None if trial.get("missing_date") else fixture["meeting_datetime"][:10],
        meeting_timezone=fixture["meeting_timezone"])


def safe_config(settings):
    return {"provider": settings.provider, "model": settings.effective_model,
            "thinking": settings.effective_thinking, "reasoning_effort": settings.effective_reasoning_effort,
            "max_output_tokens": settings.effective_max_output_tokens,
            "timeout_seconds": settings.llm_timeout_seconds, "retrieval_mode": settings.retrieval_mode,
            "chunking_engine": settings.chunking_engine, "chunking_backend": settings.chunking_backend,
            "max_context_chars": settings.max_context_chars, "reranker": settings.model_reranker,
            "jev_mode": settings.jev_mode}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reports/refactor/l4")
    parser.add_argument("--rounds", type=int, default=2, choices=(1, 2))
    parser.add_argument("--max-attempts", type=int, default=160)
    parser.add_argument("--deadline-seconds", type=int, default=2700)
    parser.add_argument("--budget-db", type=Path, help="Reuse the same global ledger across preserved pilot and confirmation phases.")
    parser.add_argument("--only", nargs="*", choices=[t["id"] for t in TRIALS])
    args = parser.parse_args()
    if args.max_attempts < 1 or args.deadline_seconds < 1:
        parser.error("attempt and time limits must be positive")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    budget_path = (args.budget_db or output / "budget.db").resolve()
    settings = Settings()
    if settings.provider not in {"deepseek", "mimo"} or settings.jev_mode != "off":
        raise SystemExit("L4 requires the existing bounded DeepSeek/MiMo provider and Jev off")
    fixture_file = ROOT / "docs/refactor_plan/synthetic_meetings.json"
    fixtures = {row["id"]: row for row in json.loads(fixture_file.read_text())["meetings"]}
    assert all(row["synthetic"] is True for row in fixtures.values())
    trials = [trial for trial in TRIALS if not args.only or trial["id"] in args.only]
    config = safe_config(settings)
    manifest = {str(path.relative_to(ROOT)): sha(path) for path in sorted((ROOT / "src/meeting_agent").glob("*.py"))}
    protocol = {"created_at": now(), "configuration": config, "rounds": args.rounds,
        "max_actual_attempts": args.max_attempts, "deadline_seconds": args.deadline_seconds,
        "budget_db": str(budget_path),
        "fixtures_sha256": sha(fixture_file), "source_manifest": manifest,
        "script_sha256": sha(__file__), "trials": trials,
        "input_policy": "Only synthetic source/title/date/timezone/derived speaker segments/query; no expected_facts or rubric sent.",
        "approval_policy": "Only FX03 local synthetic conditional proposals are approved, with exact current hash; no other automatic approval.",
        "sampling": "Two identical rounds; existing model settings retained, no gold-tuned prompts or hidden provider swaps."}
    if (output / "protocol.json").exists():
        existing = json.loads((output / "protocol.json").read_text())
        for field in ("configuration", "rounds", "fixtures_sha256", "source_manifest", "trials", "script_sha256",
                      "max_actual_attempts", "deadline_seconds", "budget_db"):
            if existing[field] != protocol[field]:
                raise SystemExit("Existing L4 protocol differs; preserve it and use a new output directory")
    else:
        save(output / "protocol.json", protocol)
    budget = GlobalBudget(budget_path, attempts=args.max_attempts, seconds=args.deadline_seconds)
    model = make_model(settings)
    trace = Trace(model, budget, output, [settings.api_key.get_secret_value(), settings.mimo_api_key.get_secret_value(),
                                          *[value.get_secret_value() for value in settings.api_tokens.values()]],
                  budget_prefix=output.name + ":")
    if (output / "model-calls.json").exists():
        trace.calls = json.loads((output / "model-calls.json").read_text())
    report = json.loads((output / "results.json").read_text()) if (output / "results.json").exists() else {
        "validation_layer": "L4", "started_at": now(), "configuration": config,
        "execution_status": "running", "trials": [], "evaluation_status": "pending_independent_review"}
    done = {row["trial_id"] for row in report["trials"]}
    consecutive_transport_failures = 0
    for repeat in range(1, args.rounds + 1):
        for trial in trials:
            identifier = f"r{repeat}-{trial['id']}"
            if identifier in done:
                continue
            before = budget.snapshot()
            if before["remaining"] < 1 or time.time() >= before["limits"]["deadline"] or consecutive_transport_failures >= 2:
                report["trials"].append({"trial_id": identifier, "fixture": trial["fixture"], "cases": trial["cases"],
                    "execution_status": "not_run", "reason": "global_budget_or_connectivity_stop"})
                continue
            trace.trial = identifier
            directory = output / "runtime" / identifier
            directory.mkdir(parents=True, exist_ok=True)
            store = Store(directory / "business.db")
            retrieval = RetrievalService(settings)
            options = {**settings.workflow_options, "refactor_enabled": True, "max_model_calls": 24}
            if trial.get("core"):
                options.update(scan_window_chars=trial["core"], scan_overlap_chars=trial["overlap"])
            flow = Workflow(store, model, directory / "checkpoints.db", retriever=retrieval,
                            max_context_chars=settings.max_context_chars, **options)
            started = time.monotonic()
            row = {"trial_id": identifier, "round": repeat, "fixture": trial["fixture"], "cases": trial["cases"],
                   "started_at": now(), "variant": trial, "execution_status": "executed"}
            try:
                meeting, _ = store.import_meeting("l4", "fixture:" + identifier, meeting_input(fixtures[trial["fixture"]], trial))
                request = RunRequest(meeting_id=meeting["meeting_id"], question=fixtures[trial["fixture"]]["queries"][trial["query"]],
                    mode=trial["mode"], scope=trial["scope"], idempotency_key=identifier,
                    retrieval_filters=RetrievalFilters(speaker=trial["speaker"]) if trial.get("speaker") else None)
                run = flow.start("l4", request)
                proposal = store.get_proposal("l4", run["run_id"])
                row.update(run_id=run["run_id"], source_revision=meeting["source_revision"], run_before_approval=run,
                           proposal_before_approval=proposal, tasks_before_approval=store.list_tasks("l4"))
                if trial.get("approve_condition") and proposal and all(
                    action.get("semantic_status") == "conditional" and action.get("condition")
                    and action.get("condition_status") in {"unknown", "unmet"} for action in proposal["actions"]
                ):
                    row["approval_result"] = flow.resume("l4", run["run_id"], ApprovalRequest(
                        proposal_hash=proposal["proposal_hash"], revision=proposal["revision"], decision="approve"),
                        actor_id="l4-evaluator")
                row["tasks_after"] = store.list_tasks("l4")
                row["events"] = store.list_events("l4", run["run_id"])
                row["windows"] = store.get_scan_windows("l4", run["run_id"])
            except Exception as exc:
                row.update(execution_status="runner_error", error_code=getattr(exc, "code", type(exc).__name__))
            finally:
                flow.close()
                store.close()
                retrieval.close()
            row["elapsed_seconds"] = round(time.monotonic() - started, 3)
            attempts = [item for item in budget.snapshot()["attempts"] if item["trial"] == trace.budget_prefix + identifier]
            row["actual_attempts"] = len(attempts)
            terminal_transport = bool(attempts) and all((item.get("result") or {}).get("error_code") in {
                "PROVIDER_TRANSIENT_ERROR", "PROVIDER_REQUEST_REJECTED", "PROVIDER_CLIENT_ERROR"} for item in attempts)
            consecutive_transport_failures = consecutive_transport_failures + 1 if terminal_transport else 0
            report["trials"].append(row)
            report["budget"] = budget.snapshot()
            report["updated_at"] = now()
            trace.write(output / "results.json", report)
            trace.persist()
            print(json.dumps({"trial": identifier, "status": row.get("run_before_approval", {}).get("status", row["execution_status"]),
                              "attempts": row["actual_attempts"], "total_attempts": report["budget"]["used"],
                              "elapsed_seconds": row["elapsed_seconds"]}, ensure_ascii=False), flush=True)
    report.update(execution_status="finished", finished_at=now(), budget=budget.snapshot())
    trace.write(output / "results.json", report)
    trace.persist()
    return 0 if all(row["execution_status"] == "executed" for row in report["trials"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
