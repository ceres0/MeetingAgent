"""Explicit server-selected chat transports. No implicit fallback or retry."""

from dataclasses import dataclass, field

import httpx
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from meeting_agent.storage import _json

ENDPOINT = "https://open.bohrium.com/openapi/model-gateway/v1"
MIMO_ENDPOINT = "https://api.xiaomimimo.com/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"
MODELS = (DEFAULT_MODEL, "qwen3.8-flash", "mimo-v2.6-flash")


class GatewaySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )
    key: SecretStr = Field(default=SecretStr(""), validation_alias="BOHRIUM_API_KEY", repr=False)
    model: str = Field(
        default=DEFAULT_MODEL,
        validation_alias="BOHRIUM_MODEL",
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$",
    )
    timeout: float = Field(default=60, ge=2, le=180, validation_alias="BOHRIUM_TIMEOUT_SECONDS")


class AgentError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass
class Gateway:
    provider = "Bohrium"
    endpoint = ENDPOINT
    limit_field = "max_tokens"
    settings: GatewaySettings
    transport: httpx.BaseTransport | None = field(default=None, repr=False)

    @property
    def available(self):
        return bool(self.settings.key.get_secret_value().strip())

    @property
    def models(self):
        return list(dict.fromkeys([self.settings.model, *MODELS])) if self.available else []

    def info(self) -> dict:
        return {
            "provider": self.provider,
            "endpoint": self.endpoint,
            "available": self.available,
            "models": self.models,
        }

    def complete(self, model, system, payload, tokens):
        import json

        if not self.available or model not in self.models:
            raise AgentError("gateway_unavailable")
        key = self.settings.key.get_secret_value().strip()
        if not key.isascii() or any(char.isspace() for char in key):
            raise AgentError("gateway_auth")
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": _json(payload)},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
            "thinking": {"type": "disabled"},
            self.limit_field: tokens,
        }
        try:
            with httpx.Client(
                timeout=httpx.Timeout(self.settings.timeout, connect=8),
                trust_env=False,
                follow_redirects=False,
                transport=self.transport,
            ) as client:
                response = client.post(
                    self.endpoint + "/chat/completions",
                    headers={"Authorization": "Bearer " + key},
                    json=body,
                )
            if response.status_code != 200:
                raise AgentError(
                    {
                        401: "gateway_auth",
                        403: "gateway_auth",
                        429: "gateway_busy",
                        402: "gateway_quota",
                        400: "gateway_rejected",
                    }.get(response.status_code, "gateway_error")
                )
            packet = response.json()
            choice = packet["choices"][0]
            if choice["finish_reason"] != "stop":
                raise AgentError("incomplete_response")
            content = choice["message"]["content"]
            if not isinstance(content, str) or len(content) > 80_000 or key in content:
                raise AgentError("invalid_response")
            result = json.loads(content)
            if not isinstance(result, dict):
                raise AgentError("invalid_response")
            usage = packet.get("usage") or {}
            count = usage.get("total_tokens")
            return result, count if type(count) is int and count >= 0 else None
        except httpx.TimeoutException:
            raise AgentError("gateway_timeout") from None
        except httpx.HTTPError:
            raise AgentError("gateway_error") from None
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
            raise AgentError("invalid_response") from None


class MiMoGateway(Gateway):
    """Use only the configured direct MiMo service, never fall through to other keys."""

    provider = "MiMo"
    endpoint = MIMO_ENDPOINT
    limit_field = "max_completion_tokens"

    @property
    def models(self):
        return [self.settings.model] if self.available else []

    @classmethod
    def from_settings(cls, config, transport=None):
        if config.mimo_base_url.rstrip("/") != MIMO_ENDPOINT:
            raise ValueError("Expected official MiMo endpoint")
        return cls(
            GatewaySettings(
                _env_file=None,
                BOHRIUM_API_KEY=config.mimo_api_key,
                BOHRIUM_MODEL=config.mimo_model,
                BOHRIUM_TIMEOUT_SECONDS=min(180, max(2, config.llm_timeout_seconds)),
            ),
            transport,
        )
