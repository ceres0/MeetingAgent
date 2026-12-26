"""Provider configuration; secrets never enter graph state or report metadata."""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True,
                                      hide_input_in_errors=True)

    provider: Literal["fake", "deepseek", "openai-codex", "mimo"] = Field(default="mimo", validation_alias="HARNESS_PROVIDER")
    api_key: SecretStr = Field(default=SecretStr(""), validation_alias="DEEPSEEK_API_KEY")
    base_url: str = Field(default="https://api.deepseek.com", validation_alias="DEEPSEEK_BASE_URL")
    model: str = Field(default="deepseek-v4-pro", validation_alias="DEEPSEEK_MODEL")
    thinking: Literal["enabled", "disabled"] = Field(default="disabled", validation_alias="DEEPSEEK_THINKING")
    reasoning_effort: Literal["low", "high", "max"] = Field(default="high", validation_alias="DEEPSEEK_REASONING_EFFORT")
    codex_model: str = Field(default="gpt-6-luna", validation_alias="CODEX_MODEL")
    codex_api_key: SecretStr = Field(default=SecretStr(""),
                                   validation_alias=AliasChoices("CODEX_API_KEY", "OPENAI_API_KEY"))
    codex_base_url: str | None = Field(default=None, validation_alias="OPENAI_BASE_URL")
    codex_reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh"] | None = Field(
        default=None, validation_alias="CODEX_REASONING_EFFORT")
    codex_path: str | None = Field(default=None, validation_alias="CODEX_PATH")
    mimo_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="MIMO_API_KEY")
    mimo_base_url: str = Field(default="https://api.xiaomimimo.com/v1", validation_alias="MIMO_BASE_URL")
    mimo_model: str = Field(default="mimo-v2.6-pro", validation_alias="MIMO_MODEL")
    mimo_thinking: Literal["enabled", "disabled"] = Field(default="disabled", validation_alias="MIMO_THINKING")
    # Independent decision provider: this key never configures generation clients.
    jev_mode: Literal["off", "shadow", "cascade"] = Field(default="off", validation_alias="AGENT_JEV_MODE")
    jev_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="JEV_OPENROUTER_API_KEY", repr=False)
    jev_model: str = Field(default="typesafe/jev-1.13", pattern=r"^(?:typesafe/jev-\d+(?:\.\d+){1,2}(?:-\d{8})?|~typesafe/jev-latest)$", validation_alias="JEV_MODEL")
    jev_timeout_seconds: float = Field(default=10, ge=1, le=60, allow_inf_nan=False, validation_alias="JEV_TIMEOUT_SECONDS")
    jev_accept_threshold: float = Field(default=0.98, ge=0.5, le=1, allow_inf_nan=False, validation_alias="JEV_ACCEPT_THRESHOLD")
    jev_max_state_chars: int = Field(default=24000, ge=1000, le=64000, validation_alias="JEV_MAX_STATE_CHARS")
    data_dir: Path = Field(default=Path("runtime"), validation_alias="AGENT_DATA_DIR")
    llm_timeout_seconds: float = Field(default=60, ge=1, le=300, validation_alias="AGENT_LLM_TIMEOUT_SECONDS")
    max_output_tokens: int = Field(default=8192, ge=256, le=32768, validation_alias="AGENT_MAX_OUTPUT_TOKENS")
    max_context_chars: int = Field(default=6000, ge=800, le=30000, validation_alias="AGENT_MAX_CONTEXT_CHARS")
    api_tokens: dict[str, SecretStr] = Field(default_factory=dict, validation_alias="AGENT_API_TOKENS", repr=False)
    # Only new runs opt in. Approval/version checks remain enforced for existing runs.
    refactor_enabled: bool = Field(default=False, validation_alias="AGENT_REFACTOR_ENABLED")
    specialist_review_enabled: bool = Field(default=True, validation_alias="AGENT_SPECIALIST_REVIEW_ENABLED")
    scan_window_chars: int = Field(default=2400, ge=32, le=30000, validation_alias="AGENT_SCAN_WINDOW_CHARS")
    scan_overlap_chars: int = Field(default=240, ge=0, le=3000, validation_alias="AGENT_SCAN_OVERLAP_CHARS")
    max_scan_windows: int = Field(default=128, ge=1, le=1000, validation_alias="AGENT_MAX_SCAN_WINDOWS")
    max_scan_candidates: int = Field(default=256, ge=1, le=256, validation_alias="AGENT_MAX_SCAN_CANDIDATES")
    max_model_calls: int = Field(default=512, ge=1, le=4096, validation_alias="AGENT_MAX_MODEL_CALLS")
    review_batch_size: int = Field(default=8, ge=1, le=64, validation_alias="AGENT_REVIEW_BATCH_SIZE")
    # Cumulative reservations are character/timeout proxies, not billed tokens.
    max_input_chars: int = Field(default=8_000_000, ge=1, le=1_000_000_000,
                                 validation_alias="AGENT_MAX_INPUT_CHARS")
    max_output_chars: int = Field(default=32_768_000, ge=1, le=1_000_000_000,
                                  validation_alias="AGENT_MAX_OUTPUT_CHARS")
    max_processing_seconds: int = Field(default=36_000, ge=1, le=86_400,
                                        validation_alias="AGENT_MAX_PROCESSING_SECONDS")
    max_output_chars_per_call: int = Field(default=64_000, ge=256, le=2_000_000,
                                           validation_alias="AGENT_MAX_OUTPUT_CHARS_PER_CALL")
    retrieval_mode: Literal["bm25", "dense", "hybrid"] = Field(default="bm25", validation_alias="AGENT_RETRIEVAL_MODE")
    retrieval_fallback: bool = Field(default=True, validation_alias="AGENT_RETRIEVAL_FALLBACK")
    retrieval_candidates: int = Field(default=20, ge=1, le=100, validation_alias="AGENT_RETRIEVAL_CANDIDATES")
    standard_route_candidates: int | None = Field(default=None, ge=1, le=100, validation_alias="AGENT_STANDARD_ROUTE_CANDIDATES")
    retrieval_pipeline: Literal["standard", "aspect"] = Field(default="standard", validation_alias="AGENT_RETRIEVAL_PIPELINE")
    retrieval_route_candidates: int = Field(default=50, ge=1, le=200, validation_alias="AGENT_RETRIEVAL_ROUTE_CANDIDATES")
    retrieval_pool_candidates: int = Field(default=80, ge=1, le=400, validation_alias="AGENT_RETRIEVAL_POOL_CANDIDATES")
    retrieval_reranking: Literal["rrf", "coverage"] = Field(default="coverage", validation_alias="AGENT_RETRIEVAL_RERANKING")
    model_reranker: Literal["none", "fused20", "route_union"] = Field(default="none", validation_alias="AGENT_MODEL_RERANKER")
    reranker_input: Literal["child", "context", "parent", "within_chain", "cross_chain"] = Field(
        default="child", validation_alias="AGENT_RERANKER_INPUT",
        description="Source input only: child, prior context, parent, or bounded dependency chain within/across inferred parents.",
    )
    query_aspect_recall: bool = Field(default=False, validation_alias="AGENT_QUERY_ASPECT_RECALL")
    aspect_coverage_selection: bool = Field(default=False, validation_alias="AGENT_ASPECT_COVERAGE_SELECTION")
    linked_parent_selection: bool = Field(default=False, validation_alias="AGENT_LINKED_PARENT_SELECTION")
    reranker_model_dir: Path = Field(default=Path("runtime/models/bge-reranker-v2-m3"), validation_alias="AGENT_RERANKER_MODEL_DIR")
    reranker_manifest: Path = Field(default=Path("reports/reranker-v1/model-manifest.json"), validation_alias="AGENT_RERANKER_MANIFEST")
    context_packing: Literal["parent", "coalesced", "coverage", "budget_whole", "budget_crop"] = Field(default="parent", validation_alias="AGENT_CONTEXT_PACKING")
    context_temporal: bool = Field(default=True, validation_alias="AGENT_CONTEXT_TEMPORAL")
    context_use_planned_aspects: bool = Field(default=False, validation_alias="AGENT_CONTEXT_USE_PLANNED_ASPECTS")
    retrieval_structure: Literal["legacy", "parent_child"] = Field(default="parent_child", validation_alias="AGENT_RETRIEVAL_STRUCTURE")
    child_chunking: Literal["turn", "semantic"] = Field(default="semantic", validation_alias="AGENT_CHILD_CHUNKING")
    parent_chunking: Literal["flat", "window", "topic"] = Field(default="topic", validation_alias="AGENT_PARENT_CHUNKING")
    chunking_backend: Literal["lexical", "embedding"] = Field(default="lexical", validation_alias="AGENT_CHUNKING_BACKEND")
    chunking_engine: Literal["v2", "v3", "v31"] = Field(default="v2", validation_alias="AGENT_CHUNKING_ENGINE")
    chunking_profile: Path | None = Field(default=None, validation_alias="AGENT_CHUNKING_PROFILE")
    semantic_child_min_chars: int = Field(default=80, ge=1, le=10000, validation_alias="AGENT_SEMANTIC_CHILD_MIN_CHARS")
    semantic_child_threshold: float = Field(default=0.55, ge=-1, le=1, validation_alias="AGENT_SEMANTIC_CHILD_THRESHOLD")
    semantic_parent_min_chars: int = Field(default=400, ge=1, le=30000, validation_alias="AGENT_SEMANTIC_PARENT_MIN_CHARS")
    semantic_parent_target_chars: int = Field(default=2000, ge=1, le=30000, validation_alias="AGENT_SEMANTIC_PARENT_TARGET_CHARS")
    semantic_parent_cohesion_weight: float = Field(default=2.5, ge=0, le=100, validation_alias="AGENT_SEMANTIC_PARENT_COHESION_WEIGHT")
    semantic_parent_boundary_penalty: float = Field(default=0.22, ge=0, le=100, validation_alias="AGENT_SEMANTIC_PARENT_BOUNDARY_PENALTY")
    semantic_parent_size_weight: float = Field(default=0.12, ge=0, le=100, validation_alias="AGENT_SEMANTIC_PARENT_SIZE_WEIGHT")
    semantic_context_unit_chars: int = Field(default=180, ge=1, le=30000, validation_alias="AGENT_SEMANTIC_CONTEXT_UNIT_CHARS")
    child_search_context: bool = Field(default=False, validation_alias="AGENT_CHILD_SEARCH_CONTEXT")
    dependency_context_chars: int = Field(default=400, ge=0, le=3000, validation_alias="AGENT_DEPENDENCY_CONTEXT_CHARS")
    parent_dependency_overlap: bool = Field(default=False, validation_alias="AGENT_PARENT_DEPENDENCY_OVERLAP")
    source_topic_refinement: bool = Field(default=False, validation_alias="AGENT_SOURCE_TOPIC_REFINEMENT")
    budget_parent_passages: bool = Field(default=False, validation_alias="AGENT_BUDGET_PARENT_PASSAGES")
    dependency_protect_cut: bool = Field(default=False, validation_alias="AGENT_DEPENDENCY_PROTECT_CUT")
    dependency_return_expansion: bool = Field(default=False, validation_alias="AGENT_DEPENDENCY_RETURN_EXPANSION")
    chunking_similarity_threshold: float = Field(default=0.55, ge=0, le=1, validation_alias="AGENT_CHUNKING_SIMILARITY_THRESHOLD")
    chunking_min_semantic_chars: int = Field(default=80, ge=1, le=5000, validation_alias="AGENT_CHUNKING_MIN_SEMANTIC_CHARS")
    child_max_chars: int = Field(default=900, ge=32, le=10000, validation_alias="AGENT_CHILD_MAX_CHARS")
    parent_max_chars: int = Field(default=6000, ge=32, le=30000, validation_alias="AGENT_PARENT_MAX_CHARS")
    parent_window_radius: int = Field(default=1, ge=0, le=10, validation_alias="AGENT_PARENT_WINDOW_RADIUS")
    parent_overlap_turns: int = Field(default=0, ge=0, le=3, validation_alias="AGENT_PARENT_OVERLAP_TURNS")
    parent_protect_dialogue_pairs: bool = Field(default=False, validation_alias="AGENT_PARENT_PROTECT_DIALOGUE_PAIRS")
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

    @model_validator(mode="after")
    def valid_candidate_depths(self):
        if self.scan_overlap_chars >= self.scan_window_chars:
            raise ValueError("scan overlap must be smaller than the core window")
        if self.linked_parent_selection:
            if self.model_reranker != "fused20" or self.reranker_input != "child":
                raise ValueError("linked parent selection requires the original fused20 child reranker")
            if self.query_aspect_recall or self.aspect_coverage_selection:
                raise ValueError("linked parent selection requires an independent return-selection experiment")
        if self.query_aspect_recall or self.aspect_coverage_selection:
            if self.query_aspect_recall and self.aspect_coverage_selection:
                raise ValueError("aspect recall and selection require independent experiments")
            if self.model_reranker != "fused20" or self.reranker_input != "child":
                raise ValueError("aspect experiments require the original fused20 child reranker")
        if self.reranker_input != "child" and self.model_reranker != "fused20":
            raise ValueError("reranker input experiments require the fixed fused20 model mode")
        if self.model_reranker != "none":
            if (not self.budget_parent_passages or self.retrieval_structure != "parent_child"
                    or self.retrieval_pipeline != "standard" or self.context_packing != "parent"
                    or self.child_search_context or self.parent_dependency_overlap or self.source_topic_refinement
                    or self.dependency_protect_cut or self.dependency_return_expansion
                    or self.retrieval_candidates != 20 or self.standard_route_candidates not in (None, 20)
                    or self.max_context_chars != 6000
                    or self.retrieval_fallback):
                raise ValueError("model reranking requires isolated B0, 20 candidates, 6000 characters, and fallback disabled")
        if self.context_packing in {"budget_whole", "budget_crop"}:
            if (not self.budget_parent_passages or self.retrieval_structure != "parent_child"
                    or self.retrieval_pipeline != "standard" or self.child_search_context
                    or self.parent_dependency_overlap or self.source_topic_refinement
                    or self.max_context_chars != 6000):
                raise ValueError("budget selection experiments require the isolated 6000-character budget-passage baseline")
        if self.dependency_protect_cut or self.dependency_return_expansion:
            if self.dependency_protect_cut and self.dependency_return_expansion:
                raise ValueError("B1 and B2 must be evaluated independently")
            if (not self.budget_parent_passages or self.retrieval_structure != "parent_child"
                    or self.retrieval_pipeline != "standard" or self.context_packing != "parent"
                    or self.child_search_context or self.parent_dependency_overlap):
                raise ValueError("dependency experiments require the isolated budget-passage baseline")
        if self.retrieval_pipeline == "aspect" and self.retrieval_pool_candidates < self.retrieval_candidates:
            raise ValueError("aspect retrieval pool must contain at least the final candidate count")
        if self.chunking_engine != "v2" or self.chunking_profile is not None or self.source_topic_refinement or self.budget_parent_passages:
            from meeting_agent.chunk_profiles import resolve_chunking_config

            resolved = resolve_chunking_config(self)
            if self.source_topic_refinement or self.budget_parent_passages:
                from meeting_agent.refined_semantic_chunking import RefinedSemanticChunkingConfig

                if not isinstance(resolved, RefinedSemanticChunkingConfig) or resolved.parent_strategy != "topic":
                    raise ValueError("source refinement and budget passages require v3.1 topic parents")
        return self

    @property
    def workflow_options(self) -> dict:
        """Public non-secret options shared by the HTTP and CLI service factories."""
        return {name: getattr(self, name) for name in (
            "refactor_enabled", "specialist_review_enabled", "scan_window_chars", "scan_overlap_chars",
            "max_scan_windows", "max_scan_candidates", "max_model_calls", "review_batch_size",
            "max_input_chars", "max_output_chars", "max_processing_seconds", "max_output_chars_per_call",
        )}

    @property
    def is_real_provider(self) -> bool:
        return self.provider in {"deepseek", "openai-codex", "mimo"}

    @property
    def effective_model(self) -> str:
        if self.provider == "openai-codex":
            return self.codex_model or "sdk-default"
        if self.provider == "mimo":
            return self.mimo_model
        if self.provider == "fake":
            return "deterministic-fixture-v1"
        return self.model

    @property
    def provider_endpoint(self) -> str | None:
        if self.provider == "openai-codex":
            return self.codex_base_url
        if self.provider == "mimo":
            return self.mimo_base_url
        return self.base_url if self.provider == "deepseek" else None

    @property
    def effective_thinking(self) -> str | None:
        if self.provider == "mimo":
            return self.mimo_thinking
        return self.thinking if self.provider == "deepseek" else None

    @property
    def effective_reasoning_effort(self) -> str | None:
        if self.provider == "openai-codex":
            return self.codex_reasoning_effort
        return self.reasoning_effort if self.provider == "deepseek" else None

    @property
    def effective_max_output_tokens(self) -> int | None:
        # The Codex SDK turn API exposes no output-token limit.
        return None if self.provider == "openai-codex" else self.max_output_tokens

    @property
    def provider_package_versions(self) -> dict[str, str]:
        if self.provider != "openai-codex":
            return {}
        packages = {}
        for name in ("openai-codex", "openai-codex-cli-bin"):
            try:
                packages[name] = version(name)
            except PackageNotFoundError:
                # Planning and offline fixtures do not require optional SDKs.
                packages[name] = "not-installed"
        return packages

    @field_validator("codex_base_url", "codex_reasoning_effort", "codex_path", mode="before")
    @classmethod
    def empty_codex_option(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("codex_base_url")
    @classmethod
    def valid_codex_endpoint(cls, value: str | None) -> str | None:
        return cls.valid_endpoint(value) if value is not None else None

    @field_validator("base_url", "mimo_base_url", "ollama_url", "qdrant_url")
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
