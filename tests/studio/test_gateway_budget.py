"""No request to a real provider. The audit is independent of the app database."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from meeting_agent.cli import app
from meeting_agent.config import Settings
from meeting_agent.studio.gateway import (
    DEFAULT_MODEL,
    AgentError,
    Gateway,
    GatewaySettings,
    MiMoGateway,
)
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from scripts.public_eval.live_compare import (
    BUDGET,
    Excerpt,
    count,
    doc_for,
    finish,
    init_ledger,
    read_packet,
    reserve,
)


def test_supports_mimo_only_explicitly_with_provider_bound_consent(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    requests = []
    sample = Excerpt(case="wire", question="结论是什么？", passages=["结论是推迟发布。"])
    doc = doc_for(sample)
    settings = Settings(
        _env_file=None, mimo_model=DEFAULT_MODEL, mimo_api_key=SecretStr("test-mimo-fixture")
    )

    def capture(req):
        requests.append(req)
        assert str(req.url) == "https://api.xiaomimimo.com/v1/chat/completions"
        assert req.headers["Authorization"] == "Bearer test-mimo-fixture"
        body = json.loads(req.content)
        assert body["max_completion_tokens"] == 2200 and "max_tokens" not in body
        assert body["thinking"] == {"type": "disabled"}
        assert "test-mimo-fixture" not in str(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps({"items": [{"text": "推迟发布", "refs": ["t1"]}]})
                        },
                    }
                ],
                "usage": {"total_tokens": 35},
            },
        )

    transport = MiMoGateway.from_settings(settings, httpx.MockTransport(capture))
    opt = ToolRequest(
        tool="ask",
        question=sample.question,
        model=DEFAULT_MODEL,
        source_revision="0" * 64,
        base_revision=0,
    )
    a = prepare(doc, opt, transport, "scope")
    b = prepare(
        doc, opt, Gateway(GatewaySettings(_env_file=None, BOHRIUM_API_KEY="fixture")), "scope"
    )
    assert a.preview["preview_hash"] != b.preview["preview_hash"]
    assert a.preview["provider"] == "MiMo" and "test-mimo" not in str(a.preview)
    assert not requests
    result = generate(transport, doc, opt, a, lambda _: None)
    assert result["engine"] == "mimo" and result["tokens"] == 35 and len(requests) == 1
    with pytest.raises(ValueError):
        MiMoGateway.from_settings(
            settings.model_copy(update={"mimo_base_url": "https://unknown.invalid"})
        )
    assert CliRunner().invoke(app, ["studio", "--offline", "--mimo"]).exit_code == 2


def test_budget_is_reserved_atomically_and_unknown_requests_stay_reserved(tmp_path):
    path = tmp_path / "ledger.sqlite"
    init_ledger(path)
    assert reserve(path, "one") is None
    init_ledger(path)
    with pytest.raises(AgentError, match="previous_request"):
        reserve(path, "one")
    finish(path, "one", "completed", {"n": 1})
    assert reserve(path, "one") == {"n": 1} and count(path) == 1

    def request(i):
        try:
            reserve(path, str(i))
            return True
        except AgentError as exc:
            assert exc.code == "request_cap"
            return False

    with ThreadPoolExecutor(6) as pool:
        assert sum(pool.map(request, range(BUDGET + 10))) == BUDGET - 1
    assert count(path) == BUDGET


def test_unaudited_missing_or_sensitive_inputs_are_rejected(tmp_path):
    data = [{"case": "one", "question": "What happened?", "passages": ["private@example.test"]}]
    path = tmp_path / "excerpt.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="unreviewed"):
        read_packet(path, "0" * 64)
    with pytest.raises(ValueError, match="contact"):
        read_packet(path, hashlib.sha256(path.read_bytes()).hexdigest())
