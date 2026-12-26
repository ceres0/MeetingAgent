"""Evaluate only explicitly reviewed redacted excerpts via the real Studio QA path.

No code path downloads meetings, reads a workspace directory or submits a whole
dataset. The caller must individually inspect a local, ID-free excerpt packet,
then bind authorization to its SHA-256. Reservations count even on timeouts.
"""

import argparse
import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import httpx
from pydantic import Field, field_validator

from meeting_agent.config import Settings
from meeting_agent.schemas import StrictModel
from meeting_agent.studio.gateway import MIMO_ENDPOINT, AgentError, MiMoGateway
from meeting_agent.studio.intelligence import POLICY, QUESTION, ToolRequest, generate, prepare
from scripts.public_eval.collect import HOME
from scripts.public_eval.sources import digest

BUDGET = 60
RUNS = HOME / "runs/mimo"
LEDGER = RUNS / "reservations.sqlite"
_SENSITIVE = re.compile(
    r"(?i:@|https?://|www\.|(?:\d[\s-]*){8}|(?:api[_ -]?key|token|secret|bearer)\b|cpk_|<[^>]+>|/(?:Users|home)/)|[A-Z][a-z]+ [A-Z][a-z]+",
)


class Excerpt(StrictModel):
    case: str = Field(pattern=r"^[a-z0-9_-]{1,44}$")
    question: str = Field(min_length=1, max_length=240)
    passages: list[str] = Field(min_length=1, max_length=5)

    @field_validator("passages")
    @classmethod
    def limited(cls, rows):
        if any(not row or len(row) > 400 for row in rows) or sum(map(len, rows)) > 1300:
            raise ValueError("only short excerpts are accepted")
        return rows


def read_packet(path, approved_sha):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != approved_sha:
        raise ValueError("unreviewed packet")
    raw = json.loads(data)
    if not isinstance(raw, list) or not 1 <= len(raw) <= BUDGET:
        raise ValueError("invalid batch")
    samples = [Excerpt.model_validate(r) for r in raw]
    if len({s.case for s in samples}) != len(samples):
        raise ValueError("duplicated case")
    if any(_SENSITIVE.search(s.question + " " + " ".join(s.passages)) for s in samples):
        raise ValueError("remove contact info, links or identifiers and review again")
    return samples


def init_ledger(path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS attempts (
            attempt INTEGER PRIMARY KEY AUTOINCREMENT,request_hash TEXT UNIQUE NOT NULL,
            created REAL NOT NULL,status TEXT NOT NULL,result TEXT
        )""")
    path.chmod(0o600)


def reserve(db_file, identifier):
    with closing(sqlite3.connect(db_file, timeout=8)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute(
            "SELECT status,result FROM attempts WHERE request_hash=?", (identifier,)
        ).fetchone()
        if prior:
            if prior[0] == "completed":
                return json.loads(prior[1])
            raise AgentError("previous_request_not_replayable")
        if db.execute("SELECT count(*) FROM attempts").fetchone()[0] >= BUDGET:
            raise AgentError("request_cap")
        db.execute(
            "INSERT INTO attempts(request_hash,created,status) VALUES(?,?,'reserved')",
            (identifier, time.time()),
        )
    return None


def count(db_file):
    with closing(sqlite3.connect(db_file)) as db:
        return db.execute("SELECT count(*) FROM attempts").fetchone()[0]


def finish(db_file, identifier, state, result):
    with closing(sqlite3.connect(db_file)) as db, db:
        db.execute(
            "UPDATE attempts SET status=?,result=? WHERE request_hash=? AND status='reserved'",
            (state, json.dumps(result, ensure_ascii=False) if result else None, identifier),
        )


class SingleRequest(httpx.HTTPTransport):
    """One POST, to a fixed host, zero redirects, zero retries and no other requests."""

    def __init__(self):
        super().__init__(retries=0, trust_env=False)
        self.used = False

    def handle_request(self, request):
        if (
            self.used
            or request.method != "POST"
            or str(request.url) != MIMO_ENDPOINT + "/chat/completions"
        ):
            raise AgentError("endpoint_rejected")
        self.used = True
        return super().handle_request(request)


def doc_for(excerpt):
    return {
        "meeting_id": "local-evaluation",
        "meeting_date": None,
        "meeting_timezone": None,
        "source_revision": "0" * 64,
        "content_revision": 0,
        "revision": 0,
        "turns": [
            {"speaker": None, "text": t, "id": f"t{i}"} for i, t in enumerate(excerpt.passages, 1)
        ],
    }


def run_one(excerpt, settings):
    gateway = MiMoGateway.from_settings(settings, transport=SingleRequest())
    if not gateway.available:
        raise AgentError("no_credentials")
    doc = doc_for(excerpt)
    payload = ToolRequest(
        question=excerpt.question,
        source_revision=doc["source_revision"],
        base_revision=0,
        tool="ask",
        model=settings.mimo_model,
    )
    plan = prepare(doc, payload, gateway, "independent")
    if plan.preview["max_requests"] != 1 or len(plan.windows) != 1:
        raise AgentError("outside_budget")
    identifier = digest(
        json.dumps([POLICY, QUESTION, settings.mimo_model, excerpt.question, plan.windows])
    )
    cached = reserve(LEDGER, identifier)
    if cached is not None:
        return cached, True
    try:
        response = generate(gateway, doc, payload, plan, lambda i: None)
        finish(LEDGER, identifier, "completed", response)
        return response, False
    except AgentError as exc:
        finish(LEDGER, identifier, exc.code, None)
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("packet", type=Path)
    p.add_argument("--reviewed-sha256", required=True)
    p.add_argument(
        "--live", action="store_true", help="Required to use the configured direct service."
    )
    args = p.parse_args()
    try:
        excerpts = read_packet(args.packet, args.reviewed_sha256)
    except (ValueError, TypeError):
        p.error("Invalid or unreviewed packet. Review locally without publishing the contents.")
    if not args.live:
        print(len(excerpts), "excerpts; dry run, no network")
        return
    settings = Settings()
    if (
        settings.mimo_base_url.rstrip("/") != MIMO_ENDPOINT
        or not settings.mimo_api_key.get_secret_value()
    ):
        p.error("official provider is not configured")
    init_ledger(LEDGER)
    for e in excerpts:
        start = time.monotonic()
        out = RUNS / (e.case + ".result.json")
        if out.exists():
            existing = json.loads(out.read_text())
            if existing["packet"] != args.reviewed_sha256:
                raise SystemExit("case name already bound")
            continue
        try:
            value, cached = run_one(e, settings)
        except AgentError as exc:
            print(e.case, "failed", exc.code, "reserved", count(LEDGER), flush=True)
            if exc.code not in {
                "invalid_response",
                "invalid_citation",
                "incomplete_response",
                "unverified_number",
                "unverified_date",
            }:
                raise SystemExit(1) from None
            value, cached = {"error": exc.code, "items": [], "tokens": None}, False
        with out.open("x", encoding="utf-8") as f:
            json.dump(
                {
                    "case": e.case,
                    "packet": args.reviewed_sha256,
                    "answer": value,
                    "cached": cached,
                    "seconds": round(time.monotonic() - start, 3),
                },
                f,
                ensure_ascii=False,
            )
        print(
            e.case,
            "items",
            len(value["items"]),
            "tokens",
            value["tokens"],
            "reserved",
            count(LEDGER),
            flush=True,
        )


if __name__ == "__main__":
    main()
