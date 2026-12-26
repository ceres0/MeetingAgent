"""Provider settings and evaluation metadata remain explicit and credential-free."""

import json
import runpy
import sys
from importlib.metadata import PackageNotFoundError
from pathlib import Path

import pytest

import meeting_agent.config as config_module
from meeting_agent.agent_evaluation import _configuration, run_evaluation
from meeting_agent.config import Settings


@pytest.fixture(autouse=True)
def isolated_provider_environment(monkeypatch):
    for name in ["HARNESS_PROVIDER", "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
                 "DEEPSEEK_THINKING", "DEEPSEEK_REASONING_EFFORT", "CODEX_API_KEY", "OPENAI_API_KEY",
                 "OPENAI_BASE_URL", "CODEX_MODEL", "CODEX_REASONING_EFFORT", "CODEX_PATH",
                 "MIMO_API_KEY", "MIMO_BASE_URL", "MIMO_MODEL", "MIMO_THINKING"]:
        monkeypatch.delenv(name, raising=False)


def test_default_provider_is_mimo_and_legacy_settings_remain_available():
    config = Settings(_env_file=None)
    assert config.provider == "mimo"
    assert config.model == "deepseek-v4-pro"
    assert config.base_url == "https://api.deepseek.com"
    assert config.thinking == "disabled" and config.reasoning_effort == "high"
    assert config.effective_model == "mimo-v2.6-pro"
    assert config.is_real_provider and config.provider_endpoint == "https://api.xiaomimimo.com/v1"


def test_deepseek_environment_still_controls_its_metadata(monkeypatch):
    for name, value in {"HARNESS_PROVIDER": "deepseek", "DEEPSEEK_MODEL": "existing-model",
                        "DEEPSEEK_THINKING": "enabled", "DEEPSEEK_REASONING_EFFORT": "max",
                        "DEEPSEEK_BASE_URL": "https://deepseek.example/v1/",
                        "CODEX_MODEL": "ignored-codex-model"}.items():
        monkeypatch.setenv(name, value)
    config = Settings(_env_file=None)
    assert config.effective_model == "existing-model"
    assert config.provider_endpoint == "https://deepseek.example/v1"
    assert config.effective_thinking == "enabled"
    assert config.effective_reasoning_effort == "max"
    assert config.is_real_provider


def test_codex_environment_is_independent_and_secret_alias_precedence_is_explicit(monkeypatch):
    for name, value in {"HARNESS_PROVIDER": "openai-codex", "CODEX_MODEL": "codex-test-model",
                        "CODEX_REASONING_EFFORT": "xhigh", "CODEX_PATH": "/tmp/test-codex",
                        "OPENAI_BASE_URL": "https://api.example/v1/",
                        "CODEX_API_KEY": "codex-test-secret", "OPENAI_API_KEY": "openai-fallback-secret",
                        "DEEPSEEK_MODEL": "ignored-deepseek-model"}.items():
        monkeypatch.setenv(name, value)
    config = Settings(_env_file=None)
    assert config.provider == "openai-codex" and config.is_real_provider
    assert config.effective_model == "codex-test-model"
    assert config.provider_endpoint == "https://api.example/v1"
    assert config.effective_thinking is None
    assert config.effective_reasoning_effort == "xhigh"
    assert config.codex_path == "/tmp/test-codex"
    assert config.codex_api_key.get_secret_value() == "codex-test-secret"
    assert "codex-test-secret" not in repr(config)
    monkeypatch.delenv("CODEX_API_KEY")
    assert Settings(_env_file=None).codex_api_key.get_secret_value() == "openai-fallback-secret"


def test_codex_sdk_defaults_do_not_require_api_credentials():
    config = Settings(_env_file=None, provider="openai-codex")
    assert config.codex_model == config.effective_model == "gpt-6-luna"
    assert config.codex_api_key.get_secret_value() == ""
    assert config.provider_endpoint is None and config.effective_reasoning_effort is None
    assert config.codex_path is None


def test_blank_optional_codex_environment_uses_sdk_defaults(monkeypatch):
    for name in ["CODEX_REASONING_EFFORT", "OPENAI_BASE_URL", "CODEX_PATH"]:
        monkeypatch.setenv(name, "")
    config = Settings(_env_file=None, provider="openai-codex")
    assert config.codex_reasoning_effort is None
    assert config.codex_base_url is None and config.codex_path is None


@pytest.mark.parametrize("endpoint", ["http://remote.example/v1", "https://user:secret-value@example.com",
                                     "https://example.com?api_key=secret-value",
                                     "https://example.com#secret-value", "missing-scheme"])
def test_codex_endpoint_rejects_unsafe_urls_without_echoing_input(endpoint):
    with pytest.raises(ValueError) as raised:
        Settings(_env_file=None, codex_base_url=endpoint)
    assert "secret-value" not in str(raised.value)


@pytest.mark.parametrize("endpoint", ["http://localhost:8000/v1", "http://127.0.0.1:8000/v1",
                                     "http://[::1]:8000/v1", "https://example.com/v1"])
def test_codex_endpoint_accepts_https_and_local_development(endpoint):
    assert Settings(_env_file=None, codex_base_url=endpoint + "/").codex_base_url == endpoint


def test_unknown_provider_and_codex_reasoning_effort_fail_validation():
    with pytest.raises(ValueError):
        Settings(_env_file=None, provider="unconfigured-provider")
    with pytest.raises(ValueError):
        Settings(_env_file=None, codex_reasoning_effort="max")


def test_evaluation_codex_metadata_uses_allowlist_and_reports_default_model():
    config = Settings(_env_file=None, provider="openai-codex", codex_api_key="codex-secret-fixture",
                      api_key="deepseek-secret-fixture", codex_path="/private/cli/path")
    metadata = _configuration(config, ["bm25"], fake=False, repetitions=1, split="all",
                              case_ids=[], order_seed=0)
    assert metadata["provider"] == "openai-codex" and metadata["model"] == "gpt-6-luna"
    assert metadata["provider_endpoint"] is None and metadata["thinking"] is None
    assert metadata["reasoning_effort"] is None
    assert metadata["max_output_tokens"] is None
    assert set(metadata["provider_package_versions"]) == {"openai-codex", "openai-codex-cli-bin"}
    serialized = json.dumps(metadata)
    assert "secret-fixture" not in serialized and "/private/cli/path" not in serialized


@pytest.mark.parametrize("installed", [False, True])
def test_codex_evaluation_planning_freezes_sdk_versions_without_constructing_clients(tmp_path, monkeypatch, installed):
    def package_version(name):
        assert name in {"openai-codex", "openai-codex-cli-bin"}
        if not installed:
            raise PackageNotFoundError(name)
        return "0.160.1"

    monkeypatch.setattr(config_module, "version", package_version)
    source = tmp_path / "dataset.json"
    source.write_text(json.dumps({
        "dataset_id": "codex-provider-fixture",
        "meetings": [{"meeting_id": "meeting-1", "title": "Public fixture",
                      "visibility": "synthetic", "meeting_date": "2026-10-07",
                      "transcript": "The group confirmed the launch."}],
        "cases": [{"case_id": "case-1", "meeting_id": "meeting-1", "question": "Was launch confirmed?",
                   "expected": {"type": "answer", "gold_quotes": ["The group confirmed the launch."]}}],
    }))
    config = Settings(_env_file=None, provider="openai-codex", data_dir=tmp_path / "runtime",
                      codex_model="codex-fixture", codex_reasoning_effort="low")

    def forbidden_factory(_):
        raise AssertionError("Planning must not create clients")

    report = run_evaluation(source, tmp_path / "plan.json", config, plan_only=True,
                            model_factory=forbidden_factory, retriever_factory=forbidden_factory,
                            archive_round_id="codex-plan", archive_change_note="SDK metadata fixture",
                            archive_root=tmp_path / "archives", archive_summary_root=tmp_path / "summaries",
                            progress=lambda _: None)
    assert report["configuration"]["provider"] == "openai-codex"
    assert report["configuration"]["model"] == "codex-fixture"
    assert report["configuration"]["reasoning_effort"] == "low"
    assert report["configuration"]["fake"] is False
    assert report["configuration"]["max_output_tokens"] is None
    expected_packages = dict.fromkeys(["openai-codex", "openai-codex-cli-bin"],
                                      "0.160.1" if installed else "not-installed")
    assert report["configuration"]["provider_package_versions"] == expected_packages
    environment_path = next((tmp_path / "archives/codex-plan/revisions").glob("*/attachments/environment.json"))
    environment = json.loads(environment_path.read_text())
    assert all(environment["packages"][name] == value for name, value in expected_packages.items())
    assert environment["packages"]["langgraph"]
    assert report["cases"] == [] and report["planned_runs"] == 1
    assert not (tmp_path / "runtime").exists()


@pytest.mark.parametrize("provider", ["fake", "deepseek"])
def test_other_providers_preserve_configured_token_limit_without_inspecting_codex_packages(monkeypatch, provider):
    def forbidden_lookup(_):
        raise AssertionError("Other providers must not inspect Codex installation")

    monkeypatch.setattr(config_module, "version", forbidden_lookup)
    config = Settings(_env_file=None, provider=provider, max_output_tokens=2048)
    assert config.effective_max_output_tokens == 2048
    assert config.provider_package_versions == {}
    metadata = _configuration(config, ["bm25"], fake=provider == "fake", repetitions=1,
                              split="all", case_ids=[], order_seed=0)
    assert metadata["max_output_tokens"] == 2048 and metadata["provider_package_versions"] == {}


def test_explicit_fake_evaluation_ignores_codex_optional_package_versions(monkeypatch):
    def forbidden_lookup(_):
        raise AssertionError("Fake evaluation must not inspect unused Codex installation")

    monkeypatch.setattr(config_module, "version", forbidden_lookup)
    metadata = _configuration(Settings(_env_file=None, provider="openai-codex"), ["bm25"],
                              fake=True, repetitions=1, split="all", case_ids=[], order_seed=0)
    assert metadata["provider"] == "fake" and metadata["provider_package_versions"] == {}


def test_live_smoke_records_codex_runtime_and_unavailable_output_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "version", lambda _: "0.160.1")
    source = Path(__file__).resolve().parents[1] / "scripts/live_smoke.py"
    main = runpy.run_path(str(source))["main"]
    config = Settings(_env_file=None, provider="openai-codex", codex_api_key="private-smoke-fixture")
    factories = []

    def mock_model(settings):
        factories.append(settings.provider)
        return object()

    class FailedWorkflow:
        def __init__(self, store, *_args, **_kwargs):
            self.store = store

        def start(self, *_):
            return {"status": "failed", "result": {}, "error": {"code": "OFFLINE_FIXTURE"}}

        def close(self):
            self.store.close()

    monkeypatch.setitem(main.__globals__, "Settings", lambda: config)
    monkeypatch.setitem(main.__globals__, "make_model", mock_model)
    monkeypatch.setitem(main.__globals__, "Workflow", FailedWorkflow)
    output = tmp_path / "smoke.json"
    monkeypatch.setattr(sys, "argv", ["live_smoke.py", "--output", str(output)])
    assert main() == 1
    report = json.loads(output.read_text())
    assert factories == ["openai-codex"]
    assert report["provider"] == "openai-codex" and report["max_output_tokens"] is None
    assert report["provider_package_versions"] == {
        "openai-codex": "0.160.1", "openai-codex-cli-bin": "0.160.1",
    }
    assert "private-smoke-fixture" not in output.read_text()
