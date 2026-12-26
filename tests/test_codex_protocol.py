"""Exercise the real optional SDK over stdio, without contacting a model service."""

import json
import os
import sys
import time
from pathlib import Path

import pytest

from meeting_agent.config import Settings
from meeting_agent.model_transport import TransportError
from meeting_agent.provider import CodexModel

pytest.importorskip("openai_codex")
pytestmark = pytest.mark.skipif(os.name == "nt", reason="Fixture uses a POSIX executable script")


SERVER = r'''
import json
import os
import sys
import time
from pathlib import Path

log = Path(LOG_PATH)
def send(data):
    print(json.dumps(data), flush=True)

for line in sys.stdin:
    request = json.loads(line)
    with log.open("a") as out:
        out.write(json.dumps({"pid": os.getpid(), "request": request}) + "\n")
    method = request.get("method")
    params = request.get("params") or {}
    if method == "initialize":
        if MODE == "timeout":
            time.sleep(60)
        result = {"serverInfo": {"name": "fixture", "version": "0.160.1"}}
    elif method == "config/read":
        result = {"config": {"cli_auth_credentials_store": "ephemeral"}, "origins": {}}
    elif method == "configRequirements/read":
        result = {"requirements": None}
    elif method == "account/login/start":
        result = {"type": "apiKey"}
    elif method == "thread/start":
        cwd = params.get("cwd", os.getcwd())
        result = {
            "thread": {"id": "fixture-thread", "sessionId": "fixture-session",
                       "cliVersion": "0.160.1", "createdAt": 0, "updatedAt": 0,
                       "cwd": cwd, "ephemeral": True, "modelProvider": "openai",
                       "preview": "", "source": "exec", "status": {"type": "idle"},
                       "turns": []},
            "model": "resolved-fixture-model", "modelProvider": "openai",
            "cwd": cwd, "approvalPolicy": "never", "approvalsReviewer": "user",
            "sandbox": {"type": "readOnly"},
        }
    elif method == "turn/start":
        turn = {"id": "fixture-turn", "items": [], "status": "inProgress"}
        send({"id": request["id"], "result": {"turn": turn}})
        usage = {"inputTokens": 13, "outputTokens": 7, "cachedInputTokens": 3,
                 "reasoningOutputTokens": 2, "totalTokens": 20}
        send({"method": "thread/tokenUsage/updated", "params": {
            "threadId": "fixture-thread", "turnId": "fixture-turn",
            "tokenUsage": {"total": usage, "last": usage}}})
        send({"method": "item/completed", "params": {
            "threadId": "fixture-thread", "turnId": "fixture-turn", "completedAtMs": 0,
            "item": {"id": "message", "type": "agentMessage", "phase": "final_answer",
                     "text": json.dumps({"queries": ["launch"], "aspects": [],
                                         "rationale": "Find evidence"})}}})
        turn["status"] = "completed"
        send({"method": "turn/completed", "params": {
            "threadId": "fixture-thread", "turn": turn}})
        continue
    elif method == "initialized" or "id" not in request:
        continue
    else:
        send({"id": request["id"], "error": {"code": -32601, "message": "unsupported"}})
        continue
    send({"id": request["id"], "result": result})
'''


def fake_runtime(tmp_path, mode="success"):
    executable = tmp_path / "codex-fixture"
    log = tmp_path / "wire.jsonl"
    executable.write_text(f"#!{sys.executable}\nLOG_PATH = {str(log)!r}\nMODE = {mode!r}\n" + SERVER)
    executable.chmod(0o700)
    # The timer includes cold interpreter and SDK startup. Leave headroom for
    # process creation on a loaded CI runner. The timeout fixture still stalls
    # for 60 s and must be killed and reaped within the existing 6 s bound.
    seconds = 3 if mode == "timeout" else 8
    settings = Settings(_env_file=None, provider="openai-codex", codex_path=str(executable),
                        codex_api_key="fixture-only", codex_model="", llm_timeout_seconds=seconds)
    return settings, log


def test_real_sdk_protocol_structured_output_usage_and_thread_isolation(tmp_path):
    config, log = fake_runtime(tmp_path)
    model = CodexModel(config)
    for _ in range(2):
        data, usage = model.complete("plan", {"question": "launch"})
        assert data["queries"] == ["launch"]
        assert usage["input_tokens"] == 13 and usage["output_tokens"] == 7
        assert usage["unknown_usage"] is False
        assert usage["model"] == "resolved-fixture-model"
    wire = [json.loads(line) for line in log.read_text().splitlines()]
    starts = [row["request"]["params"] for row in wire if row["request"].get("method") == "thread/start"]
    turns = [row["request"]["params"] for row in wire if row["request"].get("method") == "turn/start"]
    assert len(starts) == len(turns) == 2
    assert starts[0]["cwd"] != starts[1]["cwd"]
    assert all(not Path(start["cwd"]).exists() for start in starts)
    assert all(start["ephemeral"] and start["approvalPolicy"] == "never" for start in starts)
    assert all("outputSchema" in turn and "queries" in turn["outputSchema"]["properties"] for turn in turns)
    for pid in {row["pid"] for row in wire}:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_real_sdk_startup_timeout_terminates_child(tmp_path):
    from meeting_agent.codex_transport import CodexTransport

    config, log = fake_runtime(tmp_path, mode="timeout")
    started = time.monotonic()
    with pytest.raises(TransportError) as caught:
        CodexTransport(config).invoke([], schema={"type": "object", "properties": {}})
    assert "TIMEOUT" in caught.value.code
    assert time.monotonic() - started < 6
    pid = json.loads(log.read_text().splitlines()[0])["pid"]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
