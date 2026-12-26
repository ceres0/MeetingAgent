"""Stateless structured inference through the official Codex Python SDK.

Codex owns a local app-server process. Each call gets a fresh process, an
ephemeral thread, and an empty working directory; the meeting workflow keeps
ownership of evidence retrieval, tools, and human approvals.
"""

from __future__ import annotations

import copy
import json
import threading
from tempfile import TemporaryDirectory

from meeting_agent.config import Settings
from meeting_agent.model_transport import ModelResponse, TransportError


def _strict_schema(schema: dict) -> dict:
    """Adapt Pydantic schemas to Responses strict output without mutating them."""
    result = copy.deepcopy(schema)

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            value.pop("default", None)
            if value.get("type") == "object":
                # Pydantic encodes dict[Literal[…], FieldSupport] as an enum
                # of keys and a value schema. Closing additionalProperties
                # without declaring those keys silently erased all evidence.
                properties = value.setdefault("properties", {})
                names = value.pop("propertyNames", {})
                keys = names.get("enum", []) or ([names["const"]] if "const" in names else [])
                mapped = value.get("additionalProperties")
                if keys and isinstance(mapped, dict):
                    for key in keys:
                        properties[key] = {"anyOf": [copy.deepcopy(mapped), {"type": "null"}]}
                value["additionalProperties"] = False
                value["required"] = list(properties)
            for item in value.values():
                visit(item)

    visit(result)
    return result


def _restore_sparse_support(text: str) -> str:
    """Undo only the null padding introduced for finite field-support maps."""
    if "field_support" not in text:
        return text

    def compact(obj):
        support = obj.get("field_support")
        if isinstance(support, dict):
            for key in ("text", "title", "owner", "due_date", "condition", "condition_status",
                        "semantic_status", "duplicate_resolution"):
                if key in support and support[key] is None:
                    del support[key]
        return obj

    try:
        data = json.loads(text, object_hook=compact)
        return json.dumps(data, ensure_ascii=False, allow_nan=False)
    except (ValueError, RecursionError):
        # Let the normal validation path classify invalid provider output.
        return text


def _deny_approval(method: str, _params: dict | None) -> dict:
    # The SDK's default handler accepts command/file approvals. Never use it
    # for a model transport, even with approval_policy="never" configured.
    if method in {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}:
        return {"decision": "decline"}
    if method == "item/permissions/requestApproval":
        return {"permissions": {}, "scope": "turn"}
    if method == "item/tool/call":
        return {"contentItems": [], "success": False}
    if method == "item/tool/requestUserInput":
        return {"answers": {}}
    return {}


def _usage(result) -> dict | None:
    if result.usage is None:
        return None
    # A fresh thread has no previous turns. `total` includes every internal
    # model request, whereas `last` can omit earlier requests in this turn.
    observed = result.usage.total
    return {
        "input_tokens": observed.input_tokens,
        "output_tokens": observed.output_tokens,
        "total_tokens": observed.total_tokens,
        "input_token_details": {"cache_read": observed.cached_input_tokens},
        "output_token_details": {"reasoning": observed.reasoning_output_tokens},
    }


class CodexTransport:
    def __init__(self, settings: Settings):
        try:
            import openai_codex
            from openai_codex.client import CodexClient
            from openai_codex.generated import v2_all
        except ImportError:
            raise ValueError(
                "The openai-codex provider requires the Codex SDK: uv sync --extra codex"
            ) from None
        self.settings = settings
        self._sdk = openai_codex
        self._client_type = CodexClient
        self._types = v2_all

    def _config(self, cwd: str):
        key = self.settings.codex_api_key.get_secret_value()
        overrides = [
            'approval_policy="never"',
            'sandbox_mode="read-only"',
            'web_search="disabled"',
            "project_doc_max_bytes=0",
            "features.shell_tool=false",
            "features.unified_exec=false",
            "features.multi_agent=false",
            "features.multi_agent_v2=false",
            "features.apps=false",
            "features.plugins=false",
            "features.memories=false",
            "features.hooks=false",
            "features.codex_hooks=false",
            "features.view_image=false",
            "features.image_generation=false",
            "features.code_mode=false",
            "features.code_mode_only=false",
            "features.code_mode_prewarm=false",
            "features.code_mode_host=false",
            "features.shell_snapshot=false",
            "features.shell_snapshot_v2=false",
            "features.sleep_tool=false",
            "features.goals=false",
            "features.request_permissions_tool=false",
            "features.send_message_to_user_async=false",
            "features.tool_search=false",
            "features.tool_suggest=false",
            "features.skill_search=false",
            "features.skip_host_skill_discovery=true",
            "skills.include_instructions=false",
            "skills.bundled.enabled=false",
            "cloud.skills.enabled=false",
            "memories.generate_memories=false",
            "memories.use_memories=false",
            "memories.dedicated_tools=false",
            "tools.update_plan.enabled=false",
            "tools.experimental_request_user_input.enabled=false",
            "orchestrator.mcp.enabled=false",
            "notify=[]",
        ]
        if key:
            # The app-server does not honor CODEX_API_KEY. Explicit API-key
            # login is safe only when its credential store is process-local.
            overrides.append('cli_auth_credentials_store="ephemeral"')
        if self.settings.codex_base_url:
            overrides.append("openai_base_url=" + json.dumps(self.settings.codex_base_url))
        return self._sdk.CodexConfig(
            codex_bin=self.settings.codex_path,
            cwd=cwd,
            config_overrides=tuple(overrides),
            client_name="meeting_agent",
            client_title="Meeting Agent",
        )

    def invoke(self, messages, *, schema: dict) -> ModelResponse:
        instructions = []
        inputs = []
        for message in messages:
            if not isinstance(message.content, str):
                raise TransportError("PROVIDER_REQUEST_REJECTED")
            (instructions if message.type == "system" else inputs).append(message.content)

        with TemporaryDirectory(prefix="meeting-agent-codex-") as cwd:
            client = self._client_type(config=self._config(cwd), approval_handler=_deny_approval)
            expired = threading.Event()

            def expire():
                expired.set()
                try:
                    client.close()
                except Exception:
                    # The invoking thread reports a sanitized timeout. Raw
                    # subprocess diagnostics can include prompts or secrets.
                    pass

            timer = threading.Timer(self.settings.llm_timeout_seconds, expire)
            timer.daemon = True
            timer.start()
            try:
                client.start()
                if expired.is_set():
                    raise TimeoutError
                client.initialize()
                if expired.is_set():
                    raise TimeoutError
                config = client.request(
                    "config/read", {"cwd": cwd, "includeLayers": False},
                    response_model=self._types.ConfigReadResponse,
                ).config.model_dump()
                key = self.settings.codex_api_key.get_secret_value()
                if key:
                    requirements = client.request(
                        "configRequirements/read", None,
                        response_model=self._types.ConfigRequirementsReadResponse,
                    ).requirements
                    required_store = requirements.cli_auth_credentials_store if requirements else None
                    if (config.get("cli_auth_credentials_store") != "ephemeral"
                            or required_store not in (None, self._types.CliAuthCredentialsStoreMode.ephemeral)):
                        raise TransportError("CODEX_AUTH_CONFIGURATION_ERROR")
                    client.account_login_start(self._types.LoginAccountParams(
                        root=self._types.ApiKeyLoginAccountParams(type="apiKey", api_key=key),
                    ))
                # Configuration tables merge recursively: mcp_servers={} does
                # not disable servers from the user's existing Codex config.
                servers = config.get("mcp_servers") or {}
                thread_config = {"mcp_servers": {name: {"enabled": False} for name in servers}}
                started = client.thread_start(self._types.ThreadStartParams(
                    cwd=cwd,
                    ephemeral=True,
                    approval_policy=self._types.AskForApproval(root=self._types.AskForApprovalValue.never),
                    sandbox=self._types.SandboxMode.read_only,
                    model=self.settings.codex_model or None,
                    base_instructions="\n\n".join(instructions),
                    developer_instructions=(
                        "Return only the requested structured JSON. Use only the supplied input. "
                        "Do not use tools, read local files, or perform actions."
                    ),
                    config=thread_config,
                ))
                thread = self._sdk.Thread(client, started.thread.id)
                effort = (self._types.ReasoningEffort(self.settings.codex_reasoning_effort)
                          if self.settings.codex_reasoning_effort else None)
                result = thread.run(
                    "\n\n".join(inputs), output_schema=_strict_schema(schema), effort=effort,
                    approval_mode=self._sdk.ApprovalMode.deny_all,
                    sandbox=self._sdk.Sandbox.read_only,
                )
                if expired.is_set():
                    raise TimeoutError
                usage = _usage(result)
                if result.status != self._types.TurnStatus.completed:
                    raise TransportError("PROVIDER_TURN_FAILED", usage_metadata=usage,
                                         finish_reason=result.status.value)
                if not result.final_response:
                    raise TransportError("MODEL_EMPTY_RESPONSE", usage_metadata=usage)
                return ModelResponse(_restore_sparse_support(result.final_response), usage,
                                     {"finish_reason": "stop", "model": started.model})
            except TransportError:
                raise
            except Exception as exc:
                if expired.is_set() or isinstance(exc, TimeoutError):
                    raise TransportError("PROVIDER_TIMEOUT", transient=True) from None
                if isinstance(exc, FileNotFoundError):
                    raise TransportError("CODEX_RUNTIME_UNAVAILABLE") from None
                transient = self._sdk.is_retryable_error(exc) or isinstance(
                    exc, (self._sdk.TransportClosedError, ConnectionError)
                )
                raise TransportError(
                    "PROVIDER_TRANSIENT_ERROR" if transient else "PROVIDER_REQUEST_REJECTED",
                    transient=transient,
                ) from None
            finally:
                timer.cancel()
                timer.join()
                try:
                    client.close()
                except Exception:
                    raise TransportError("PROVIDER_CLIENT_ERROR") from None
