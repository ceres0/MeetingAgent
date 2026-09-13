"""Configuration compatible with the existing DeepSeek .env; secrets never enter graph state."""

from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True,
                                      hide_input_in_errors=True)

    provider: Literal["fake", "deepseek"] = Field(default="fake", validation_alias="HARNESS_PROVIDER")
    api_key: SecretStr = Field(default=SecretStr(""), validation_alias="DEEPSEEK_API_KEY")
    base_url: str = Field(default="https://api.deepseek.com", validation_alias="DEEPSEEK_BASE_URL")
    model: str = Field(default="deepseek-v4-pro", validation_alias="DEEPSEEK_MODEL")
    thinking: Literal["enabled", "disabled"] = Field(default="disabled", validation_alias="DEEPSEEK_THINKING")
    reasoning_effort: Literal["low", "high", "max"] = Field(default="high", validation_alias="DEEPSEEK_REASONING_EFFORT")
    data_dir: Path = Field(default=Path("runtime"), validation_alias="AGENT_DATA_DIR")
    llm_timeout_seconds: float = Field(default=60, ge=1, le=300, validation_alias="AGENT_LLM_TIMEOUT_SECONDS")
    max_output_tokens: int = Field(default=8192, ge=256, le=32768, validation_alias="AGENT_MAX_OUTPUT_TOKENS")
    max_context_chars: int = Field(default=6000, ge=800, le=30000, validation_alias="AGENT_MAX_CONTEXT_CHARS")
    api_tokens: dict[str, SecretStr] = Field(default_factory=dict, validation_alias="AGENT_API_TOKENS", repr=False)
    retrieval_mode: Literal["bm25", "dense", "hybrid"] = Field(default="bm25", validation_alias="AGENT_RETRIEVAL_MODE")
    retrieval_fallback: bool = Field(default=True, validation_alias="AGENT_RETRIEVAL_FALLBACK")
    retrieval_candidates: int = Field(default=20, ge=1, le=100, validation_alias="AGENT_RETRIEVAL_CANDIDATES")
    ollama_url: str = Field(default="http://127.0.0.1:11434", validation_alias="OLLAMA_BASE_URL")
    embedding_model: str = Field(default="bge-m3", validation_alias="EMBEDDING_MODEL")
    embedding_dimension: int = Field(default=1024, ge=1, le=4096, validation_alias="EMBEDDING_DIMENSION")
    embedding_batch_size: int = Field(default=16, ge=1, le=64, validation_alias="EMBEDDING_BATCH_SIZE")
    embedding_timeout: float = Field(default=120, ge=1, le=600, validation_alias="EMBEDDING_TIMEOUT_SECONDS")
    embedding_num_gpu: int | None = Field(default=0, ge=0, validation_alias="EMBEDDING_NUM_GPU")
    qdrant_url: str = Field(default="http://127.0.0.1:6333", validation_alias="QDRANT_URL")
    qdrant_collection: str = Field(default="meeting_chunks_bge_m3", validation_alias="QDRANT_COLLECTION", min_length=1, max_length=100)
    qdrant_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="QDRANT_API_KEY")
    vector_exact: bool = Field(default=True, validation_alias="AGENT_VECTOR_EXACT")

    @field_validator("base_url", "ollama_url", "qdrant_url")
    @classmethod
    def valid_endpoint(cls, value: str) -> str:
        parsed = urlparse(value)
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("base URL must be an endpoint without credentials or query")
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("provider endpoint requires HTTPS except localhost")
        return value.rstrip("/")

    @field_validator("api_tokens")
    @classmethod
    def valid_tokens(cls, value: dict[str, SecretStr]) -> dict[str, SecretStr]:
        tokens = [v.get_secret_value() for v in value.values()]
        if any(not key or len(token) < 16 for key, token in zip(value, tokens, strict=True)):
            raise ValueError("workspace names cannot be empty; API tokens must be at least 16 characters")
        if len(set(tokens)) != len(tokens):
            raise ValueError("API tokens must be unique per workspace")
        return value
