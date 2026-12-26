"""Physical-call budget and trace for bounded, resumable model experiments."""

import json
import re
import signal
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from meeting_agent.agent_evaluation import _now, _save
from meeting_agent.model_transport import TransportError


class EvaluationBudget:
    """Reserve before every physical request; interruption never refunds it."""

    def __init__(self, path, *, max_requests=60, max_seconds=1200, max_input_chars=2_000_000):
        if (any(type(value) is not int for value in (max_requests, max_seconds, max_input_chars))
                or not 1 <= max_requests <= 60 or not 1 <= max_seconds <= 1200 or max_input_chars < 1):
            raise ValueError("evaluation limits must fit the declared 60 request / 20 minute ceiling")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS limits(id INTEGER PRIMARY KEY, max_requests INTEGER, max_seconds INTEGER, max_input_chars INTEGER, started REAL, deadline REAL)")
            db.execute("INSERT OR IGNORE INTO limits VALUES(1,?,?,?,?,?)", (max_requests, max_seconds, max_input_chars, time.time(), time.time() + max_seconds))
            previous = db.execute("SELECT max_requests,max_seconds,max_input_chars FROM limits WHERE id=1").fetchone()
            if previous != (max_requests, max_seconds, max_input_chars):
                raise ValueError("cannot change an existing physical budget")
            db.execute("CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY AUTOINCREMENT, trial_id TEXT, stage TEXT, input_chars INTEGER, reserved_at TEXT, outcome TEXT, usage TEXT)")

    def reserve(self, trial_id, stage, input_chars):
        if type(input_chars) is not int or input_chars < 0:
            raise ValueError("input characters must be a nonnegative integer")
        with sqlite3.connect(self.path, timeout=30) as db:
            db.execute("BEGIN IMMEDIATE")
            limit, _, char_limit, _, deadline = db.execute("SELECT max_requests,max_seconds,max_input_chars,started,deadline FROM limits WHERE id=1").fetchone()
            count, used_chars = db.execute("SELECT COUNT(*),COALESCE(SUM(input_chars),0) FROM requests").fetchone()
            remaining_seconds = deadline - time.time()
            if count >= limit or used_chars + input_chars > char_limit or remaining_seconds <= 0:
                raise TransportError("EVALUATION_BUDGET_EXHAUSTED", transient=False)
            identifier = db.execute("INSERT INTO requests(trial_id,stage,input_chars,reserved_at) VALUES(?,?,?,?)", (trial_id, stage, input_chars, _now())).lastrowid
        return identifier, remaining_seconds

    def finish(self, identifier, outcome, usage=None):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE requests SET outcome=?,usage=? WHERE id=?", (outcome, json.dumps(usage), identifier))

    def snapshot(self):
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            limits = dict(db.execute("SELECT * FROM limits WHERE id=1").fetchone())
            rows = [dict(row) for row in db.execute("SELECT * FROM requests ORDER BY id")]
        for row in rows:
            row["usage"] = json.loads(row["usage"]) if row["usage"] else None
        return {"limits": limits, "used_requests": len(rows), "remaining_requests": limits["max_requests"] - len(rows),
                "expired": time.time() >= limits["deadline"], "requests": rows}


@contextmanager
def _deadline(seconds):
    # The CLI runs synchronous model calls on the main thread. An alarm also
    # bounds a request that starts just before the persisted run deadline.
    enabled = threading.current_thread() is threading.main_thread() and hasattr(signal, "setitimer")
    if not enabled:
        yield
        return
    old_handler = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()

    def expired(_signal, _frame):
        raise TransportError("EVALUATION_DEADLINE", transient=False)

    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, max(.001, seconds))
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
        if old_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, max(.001, old_timer[0] - (time.monotonic() - started)), old_timer[1])


def _usage(raw):
    raw = raw or {}
    return {key: raw.get(key) if type(raw.get(key)) is int and raw[key] >= 0 else None
            for key in ("input_tokens", "output_tokens")}


class JourneyTrace:
    def __init__(self, model, directory, budget=None, secrets=()):
        self.model, self.directory, self.budget = model, Path(directory), budget
        self.directory.mkdir(parents=True, exist_ok=True)
        self.secrets = tuple(value for value in secrets if isinstance(value, str) and value)
        self.trial_id, self.stage = "unset", "unset"
        self.calls_path = self.directory / "model-calls.json"
        self.calls = json.loads(self.calls_path.read_text()) if self.calls_path.exists() else []
        self.original_complete = model.complete
        self.original_invoke = getattr(model, "_invoke", None)
        if budget is not None:
            if self.original_invoke is None:
                raise ValueError("live evaluation requires an observable physical transport")
            model._invoke = self.invoke
        model.complete = self.complete

    def save(self, path, value):
        def redact(item):
            if isinstance(item, str):
                for secret in self.secrets:
                    item = item.replace(secret, "[REDACTED]")
                    for ascii_only in (False, True):
                        # Transport content is itself a JSON string. Redact
                        # its escaped representation without invalidating it.
                        item = item.replace(json.dumps(secret, ensure_ascii=ascii_only)[1:-1], "[REDACTED]")
                return item
            if isinstance(item, dict):
                return {redact(str(key)): redact(child) for key, child in item.items()}
            if isinstance(item, (tuple, list)):
                return [redact(child) for child in item]
            return item
        _save(Path(path), redact(value))

    def complete(self, stage, payload):
        self.stage = stage
        row = {"trial_id": self.trial_id, "stage": stage, "payload": payload, "started_at": _now()}
        started = time.monotonic()
        try:
            result, usage = self.original_complete(stage, payload)
            row.update(output=result, usage=usage, outcome="completed")
            return result, usage
        except BaseException as error:
            code = getattr(error, "code", type(error).__name__)
            row.update(outcome="failed", error_code=code if re.fullmatch(r"[A-Za-z0-9_]{1,100}", code) else "MODEL_ERROR")
            raise
        finally:
            row["latency_ms"] = (time.monotonic() - started) * 1000
            self.calls.append(row)
            self.save(self.calls_path, self.calls)

    def invoke(self, client, messages, schema):
        wire = [{"role": message.type, "content": message.content} for message in messages]
        identifier, remaining = self.budget.reserve(self.trial_id, self.stage, sum(len(row["content"]) for row in wire))
        try:
            with _deadline(remaining):
                response = self.original_invoke(client, messages, schema)
            usage = _usage(response.usage_metadata)
            self.budget.finish(identifier, "completed", usage)
            self.save(self.directory / "transport" / f"{identifier:04d}.json", {
                "trial_id": self.trial_id, "stage": self.stage, "request_id": identifier,
                "messages": wire, "response_content": response.content, "usage": usage,
                "finish_reason": (response.response_metadata or {}).get("finish_reason"),
            })
            return response
        except BaseException as error:
            usage = _usage(getattr(error, "usage_metadata", None))
            self.budget.finish(identifier, "failed", usage)
            raise
        finally:
            self.save(self.directory / "budget.json", self.budget.snapshot())

    def trial_usage(self, trial_id):
        if self.budget is None:
            return {"input_tokens": None, "output_tokens": None, "physical_requests": 0, "cost_usd": None, "unknown_usage": True}
        rows = [row for row in self.budget.snapshot()["requests"] if row["trial_id"] == trial_id]
        totals = {}
        for key in ("input_tokens", "output_tokens"):
            values = [(row.get("usage") or {}).get(key) for row in rows]
            totals[key] = sum(values) if values and all(value is not None for value in values) else None
            totals["known_" + key] = sum(value for value in values if value is not None)
        return {**totals, "physical_requests": len(rows), "cost_usd": None,
                "unknown_usage": any(totals[key] is None for key in ("input_tokens", "output_tokens"))}

    def close(self):
        self.model.complete = self.original_complete
        if self.original_invoke is not None:
            self.model._invoke = self.original_invoke
