"""Agent routing and coverage gates. Synthetic documents and no provider calls."""

from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from meeting_agent.studio import generation_mode as mode
from meeting_agent.studio.gateway import AgentError
from scripts.public_eval import coverage_report as score
from scripts.public_eval.coverage_ballots import resolve, valid
from scripts.public_eval.coverage_facts import anchored
from tests.studio.test_actions import OTHER, seed, version
from tests.studio.test_evidence_generation import QUESTION, sample
from tests.studio.test_evidence_windows import TURNS, gateway
from tests.studio.test_intelligence import wait


def test_only_explicit_local_ask_works_without_a_provider(client):
    path, doc = seed(client, "\n".join(f"{speaker}：{text}" for _, speaker, text in TURNS))
    api = path + "/ask"
    req = dict(version(doc), question=QUESTION, local_excerpts=True)
    real = client.app.state.studio.gateway
    real.complete = Mock(side_effect=AssertionError("unapproved call"))
    result = client.post(api, json=req)
    assert result.status_code == 200
    answer = result.json()
    assert answer["requests"] == 0 and answer["tokens"] == 0
    assert answer["engine"] == "local-index" and len(answer["items"]) == 2
    assert client.post(api, json=req, headers=OTHER).status_code == 404
    assert client.post(api, json=dict(req, base_revision=5)).status_code == 409
    for bad in (
        dict(semantic=True),
        dict(strict=True),
        dict(chapter_start="t1"),
        dict(local_excerpts=1),
        dict(question="谁负责？"),
    ):
        assert client.post(api, json=req | bad).status_code == 422
    real.complete.assert_not_called()


def test_local_job_has_no_cloud_path_or_duplicate_execution(client, monkeypatch):
    monkeypatch.setattr(mode, "SELECTION", "auto")
    path, doc = seed(client, "\n".join(f"{speaker}：{text}" for _, speaker, text in TURNS))
    api = path + "/assist"
    stub = gateway({})
    client.app.state.studio.gateway = stub
    data = dict(version(doc), question=QUESTION, tool="ask", model="test")
    view = client.post(api + "/preview", json=data).json()
    assert view["indexed_evidence"] and view["max_requests"] == 0
    packet = dict(data, allow_cloud=False, preview_hash=view["preview_hash"], request_key="single")
    job = client.post(api, json=packet).json()
    result = wait(client, job)
    assert result["part"] == 0 and result["result"]["requests"] == 0
    assert client.post(api, json=packet).json()["job_id"] == job["job_id"]
    assert client.post(api, json=dict(packet, indexed_evidence=False)).status_code == 422
    assert (
        client.post(api, json=dict(packet, indexed_evidence=False, allow_cloud=True)).status_code
        == 409
    )
    stub.complete.assert_not_called()


@pytest.mark.parametrize("value", [1, 0, "false", "true", None])
def test_no_consent_coercion(value):
    with pytest.raises(ValidationError):
        mode.ApprovedTool(
            model="test",
            tool="ask",
            source_revision="0" * 64,
            base_revision=0,
            question=QUESTION,
            preview_hash="1" * 64,
            request_key="q",
            allow_cloud=value,
        )


def test_local_permission_never_invokes_remote_if_strategy_changes(monkeypatch):
    doc, request = sample(TURNS)
    stub = gateway({})
    monkeypatch.setattr(mode, "SELECTION", "auto")
    req = mode.ApprovedTool(
        **request.model_dump(), preview_hash="0" * 64, request_key="q", allow_cloud=False
    )
    plan = mode.prepare(doc, req, stub, "scope")
    assert plan.preview["max_requests"] == 0
    monkeypatch.setattr(mode.evidence_routing, "use_local", lambda *_: False)
    with pytest.raises(AgentError):
        mode.prepare(doc, req, stub, "scope")
    opposite = mode.prepare(doc, request, stub, "scope")
    with pytest.raises(AgentError):
        mode.generate(stub, doc, req, opposite, lambda _: None)
    stub.complete.assert_not_called()


def test_fact_support_and_dispute():
    assert valid("A24") and not any(map(valid, ["A", "P2", "A11", "A43", "A10", "U00"]))
    assert resolve(["A13", "A2", "A12"]) == "A12"
    assert resolve(["S0", "A1", "B0"]) == "S0"
    assert resolve(["S0", "A1", "B0"], True) == "U0"
    key = [1, "待核实", ["质控组", "尚未"]]
    assert anchored(key, dict(refs=["t1"], text="质控组尚未完成。"))
    assert not anchored(key, dict(refs=["t1"], text="尚未指定质控组。"))
    assert not anchored(key, dict(refs=["t2"], text="质控组尚未完成。"))


def test_coverage_can_be_supported_by_another_turn_and_is_not_counted_twice():
    keys = [[1, []], [2, []], [3, []], [1, []]]
    labels = ["A13", "A3", "A2"]
    items = [[0, 1, 10, "1"], [0, 1, 10, ""], [0, 2, 10, "2"]]
    metrics = score.measure([0, 1, 2], ["ok", [0, 2, 1]], labels, items, keys)
    assert metrics["points"] == 2 and metrics["exact"] == 1 and metrics["alternative"] == 1
    assert metrics["wrong_turn"] == 1 and metrics["incomplete"] == 1
    assert metrics["a"] == metrics["b"] == 1
    assert score.measure([0], ["ok", [0]], labels, items, keys, cap=9)["points"] == 0


def test_coverage_gain_cannot_override_risk_and_cost_gates():
    base = dict(
        supported=50,
        blocked=0,
        unsafe=0,
        actor_miss=0,
        cause_miss=0,
        shown=31,
        useful=29,
        points=32,
        a=14,
        b=18,
        exact=23,
        tokens=100,
    )
    good = dict(base, blocked=1, points=34, a=16, tokens=110)
    assert all(score.gates(good, base).values())
    for field, value in dict(
        blocked=2,
        actor_miss=1,
        cause_miss=1,
        unsafe=1,
        points=32,
        exact=22,
        shown=30,
        useful=28,
        b=17,
        tokens=111,
    ).items():
        assert not all(score.gates(good | {field: value}, base).values())
