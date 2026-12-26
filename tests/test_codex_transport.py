"""SDK contract tests with typed responses; no real Codex inference is used."""

import copy
import os
import threading
from pathlib import Path
from unittest.mock import create_autospec

import pytest
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import SecretStr

sdk = pytest.importorskip("openai_codex")

from openai_codex.client import CodexClient  # noqa: E402
from openai_codex.generated import v2_all as types  # noqa: E402

from meeting_agent.codex_transport import (  # noqa: E402
    CodexTransport,
    _deny_approval,
    _strict_schema,
)
from meeting_agent.config import Settings  # noqa: E402
from meeting_agent.model_transport import TransportError  # noqa: E402
from meeting_agent.schemas import AnchoredCoverageReview, Draft, ModelDraft, Plan  # noqa: E402


def result(*, response='{"queries":["发布"],"aspects":[],"rationale":"核实"}', usage=True,
           status=types.TurnStatus.completed):
    count = types.TokenUsageBreakdown(input_tokens=12, output_tokens=8, total_tokens=20,
                                     cached_input_tokens=3, reasoning_output_tokens=2)
    return sdk.TurnResult(
        id="turn-fixture", status=status, error=None, started_at=None, completed_at=None,
        duration_ms=None, final_response=response, items=[],
        usage=types.ThreadTokenUsage(last=count.model_copy(update={"input_tokens": 1}), total=count)
        if usage else None,
    )


@pytest.fixture
def transport(monkeypatch):
    adapter = CodexTransport(Settings(_env_file=None, provider="openai-codex", codex_api_key=""))
    clients = []
    threads = []
    configs = []

    def make_client(*, config, approval_handler):
        client = create_autospec(CodexClient, instance=True)
        resolved = {"mcp_servers": {"existing-service": {"command": "unused"}}}
        if 'cli_auth_credentials_store="ephemeral"' in config.config_overrides:
            resolved["cli_auth_credentials_store"] = "ephemeral"
        configuration = types.ConfigReadResponse(
            config=types.Config.model_validate(resolved),
            origins={},
        )
        client.request.side_effect = lambda method, *_args, **_kwargs: (
            configuration if method == "config/read"
            else types.ConfigRequirementsReadResponse(requirements=None)
        )
        client.thread_start.return_value = types.ThreadStartResponse.model_construct(
            model="resolved-test-model", thread=types.Thread.model_construct(id=f"thread-{len(clients)}"),
        )
        client.approval_handler = approval_handler
        clients.append(client)
        configs.append(config)
        return client

    adapter._client_type = make_client
    original_thread = sdk.Thread

    def thread_factory(client, thread_id):
        thread = create_autospec(original_thread, instance=True)
        thread.run.return_value = result()
        threads.append(thread)
        return thread

    monkeypatch.setattr(sdk, "Thread", thread_factory)
    return adapter, clients, threads, configs


MESSAGES = [SystemMessage(content="Extract supported facts."), HumanMessage(content="会议内容")]


def test_fresh_process_and_thread_for_every_invocation_with_verified_usage(transport):
    adapter, clients, threads, configs = transport
    first = adapter.invoke(MESSAGES, schema=Plan.model_json_schema())
    second = adapter.invoke(MESSAGES, schema=Plan.model_json_schema())
    assert first == second
    assert first.usage_metadata["input_tokens"] == 12
    assert first.usage_metadata["output_tokens"] == 8
    assert first.usage_metadata["input_token_details"]["cache_read"] == 3
    assert first.response_metadata == {"finish_reason": "stop", "model": "resolved-test-model"}
    assert len(clients) == len(threads) == 2
    assert configs[0].cwd != configs[1].cwd
    for client, config, thread in zip(clients, configs, threads, strict=True):
        assert not Path(config.cwd).exists()
        assert config.env is None
        client.close.assert_called_once()
        client.account_login_start.assert_not_called()
        params = client.thread_start.call_args.args[0]
        assert params.ephemeral is True
        assert params.model == "gpt-6-luna"
        assert params.sandbox == types.SandboxMode.read_only
        assert params.approval_policy.root == types.AskForApprovalValue.never
        assert params.base_instructions == "Extract supported facts."
        assert params.config["mcp_servers"] == {"existing-service": {"enabled": False}}
        assert thread.run.call_args.args == ("会议内容",)
        assert thread.run.call_args.kwargs["approval_mode"] == sdk.ApprovalMode.deny_all
        assert thread.run.call_args.kwargs["sandbox"] == sdk.Sandbox.read_only


def test_explicit_configuration_does_not_change_process_environment(transport):
    adapter, clients, threads, configs = transport
    adapter.settings = Settings(_env_file=None, provider="openai-codex", codex_model="fixture-model",
                                codex_api_key="fixture-secret", codex_base_url="https://fixture.invalid/v1",
                                codex_path="/tmp/fixture-codex", codex_reasoning_effort="high")
    before = dict(os.environ)
    adapter.invoke(MESSAGES, schema=Plan.model_json_schema())
    assert dict(os.environ) == before
    assert configs[0].codex_bin == "/tmp/fixture-codex"
    assert configs[0].env is None
    assert 'cli_auth_credentials_store="ephemeral"' in configs[0].config_overrides
    login = clients[0].account_login_start.call_args.args[0]
    assert login.root.api_key == "fixture-secret"
    assert login.root.type == "apiKey"
    assert 'openai_base_url="https://fixture.invalid/v1"' in configs[0].config_overrides
    assert clients[0].thread_start.call_args.args[0].model == "fixture-model"
    assert threads[0].run.call_args.kwargs["effort"] == types.ReasoningEffort.high


@pytest.mark.parametrize("configured,required", [
    ("file", None), ("ephemeral", types.CliAuthCredentialsStoreMode.file),
    ("ephemeral", types.CliAuthCredentialsStoreMode.keyring),
])
def test_api_key_login_refuses_any_persistent_credentials_store(transport, configured, required):
    adapter, clients, _, _ = transport
    adapter.settings = adapter.settings.model_copy(update={"codex_api_key": SecretStr("private")})
    original = adapter._client_type

    def factory(**kwargs):
        client = original(**kwargs)
        client.request.side_effect = [
            types.ConfigReadResponse(config=types.Config.model_validate({
                "cli_auth_credentials_store": configured}), origins={}),
            types.ConfigRequirementsReadResponse(requirements=types.ConfigRequirements(
                cli_auth_credentials_store=required)),
        ]
        return client

    adapter._client_type = factory
    with pytest.raises(TransportError, match="CODEX_AUTH_CONFIGURATION_ERROR"):
        adapter.invoke(MESSAGES, schema=Plan.model_json_schema())
    clients[0].account_login_start.assert_not_called()
    clients[0].thread_start.assert_not_called()


@pytest.mark.parametrize("schema_type", [Plan, Draft, ModelDraft, AnchoredCoverageReview])
def test_structured_schema_is_strict_and_preserves_nullable_fields(schema_type):
    original = schema_type.model_json_schema()
    before = copy.deepcopy(original)
    strict = _strict_schema(original)
    assert original == before

    def check(value):
        if isinstance(value, list):
            for item in value:
                check(item)
        elif isinstance(value, dict):
            assert "default" not in value
            if value.get("type") == "object":
                assert value["additionalProperties"] is False
                assert set(value["required"]) == set(value["properties"])
            for item in value.values():
                check(item)

    check(strict)
    if schema_type is Draft:
        assert {"type": "null"} in strict["$defs"]["Action"]["properties"]["owner"]["anyOf"]


@pytest.mark.parametrize("method,expected", [
    ("item/commandExecution/requestApproval", {"decision": "decline"}),
    ("item/fileChange/requestApproval", {"decision": "decline"}),
    ("item/permissions/requestApproval", {"permissions": {}, "scope": "turn"}),
    ("item/tool/call", {"contentItems": [], "success": False}),
    ("item/tool/requestUserInput", {"answers": {}}),
    ("unknown/request", {}),
])
def test_approvals_are_never_granted(method, expected):
    assert _deny_approval(method, {"secret": "private input"}) == expected


@pytest.mark.parametrize("error,code,transient", [
    (RuntimeError("sensitive transcript fixture-secret"), "PROVIDER_REQUEST_REJECTED", False),
    (sdk.ServerBusyError(-32000, "fixture-secret"), "PROVIDER_TRANSIENT_ERROR", True),
    (sdk.TransportClosedError("fixture-secret"), "PROVIDER_TRANSIENT_ERROR", True),
    (FileNotFoundError("private-path fixture-secret"), "CODEX_RUNTIME_UNAVAILABLE", False),
])
def test_errors_are_sanitized_and_process_is_closed(transport, error, code, transient):
    adapter, clients, _, configs = transport
    original = adapter._client_type

    def factory(**kwargs):
        client = original(**kwargs)
        client.initialize.side_effect = error
        return client

    adapter._client_type = factory
    with pytest.raises(TransportError) as raised:
        adapter.invoke(MESSAGES, schema=Plan.model_json_schema())
    assert raised.value.code == code
    assert raised.value.transient is transient
    assert "fixture-secret" not in str(raised.value)
    assert raised.value.__suppress_context__ is True
    clients[0].close.assert_called_once()
    assert not Path(configs[0].cwd).exists()


def test_initialization_timeout_closes_client_and_cleans_working_directory(transport):
    adapter, clients, _, configs = transport
    adapter.settings = adapter.settings.model_copy(update={"llm_timeout_seconds": 0.02})
    original = adapter._client_type
    closed = threading.Event()

    def factory(**kwargs):
        client = original(**kwargs)
        client.close.side_effect = closed.set
        client.initialize.side_effect = lambda: closed.wait(2)
        return client

    adapter._client_type = factory
    with pytest.raises(TransportError, match="PROVIDER_TIMEOUT"):
        adapter.invoke(MESSAGES, schema=Plan.model_json_schema())
    assert closed.is_set()
    assert not Path(configs[0].cwd).exists()


def test_cleanup_error_is_sanitized(transport):
    adapter, _, _, _ = transport
    original = adapter._client_type

    def factory(**kwargs):
        client = original(**kwargs)
        client.close.side_effect = RuntimeError("private prompt or credentials")
        return client

    adapter._client_type = factory
    with pytest.raises(TransportError, match="^PROVIDER_CLIENT_ERROR$"):
        adapter.invoke(MESSAGES, schema=Plan.model_json_schema())


@pytest.mark.parametrize("response,expected", [
    (result(usage=False), None),
    (result(response=None), "MODEL_EMPTY_RESPONSE"),
    (result(status=types.TurnStatus.interrupted), "PROVIDER_TURN_FAILED"),
])
def test_absent_usage_empty_output_and_incomplete_turns(transport, monkeypatch, response, expected):
    adapter, _, _, _ = transport

    class ResponseThread:
        def __init__(self, *_args):
            pass

        def run(self, *_args, **_kwargs):
            return response

    monkeypatch.setattr(sdk, "Thread", ResponseThread)
    if expected:
        with pytest.raises(TransportError) as raised:
            adapter.invoke(MESSAGES, schema=Plan.model_json_schema())
        assert raised.value.code == expected
        assert raised.value.usage_metadata["input_tokens"] == 12
    else:
        assert adapter.invoke(MESSAGES, schema=Plan.model_json_schema()).usage_metadata is None
