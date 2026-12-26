"""MiMo settings and reproducible reports do not inherit other providers' secrets."""

import copy
import json

import pytest

import meeting_agent.config as config_module
from meeting_agent.agent_evaluation import _configuration, canonical_sha256, run_evaluation
from meeting_agent.config import Settings
from meeting_agent.evaluation_comparison import _configuration as comparison_configuration
from meeting_agent.evaluation_comparison import compare_evaluations
from meeting_agent.evaluation_review import _template, import_annotations, output_fingerprint
from meeting_agent.provider import FakeModel

SECRET = "private-mimo-credential-fixture"


@pytest.fixture(autouse=True)
def isolated_provider_environment(monkeypatch):
    for name in ["HARNESS_PROVIDER", "MIMO_API_KEY", "MIMO_BASE_URL", "MIMO_MODEL", "MIMO_THINKING",
                 "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "DEEPSEEK_THINKING",
                 "DEEPSEEK_REASONING_EFFORT", "CODEX_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL",
                 "CODEX_MODEL", "CODEX_REASONING_EFFORT", "CODEX_PATH", "AGENT_MAX_OUTPUT_TOKENS"]:
        monkeypatch.delenv(name, raising=False)


def config(**kwargs):
    return Settings(_env_file=None, provider="mimo", **kwargs)


def metadata(settings):
    return _configuration(settings, ["bm25"], fake=False, repetitions=1,
                          split="all", case_ids=[], order_seed=0)


def test_mimo_defaults_use_independent_credentials_and_supported_model():
    settings = config()
    assert settings.provider == "mimo" and settings.is_real_provider
    assert settings.mimo_api_key.get_secret_value() == ""
    assert settings.effective_model == "mimo-v2.6-pro"
    assert settings.provider_endpoint == "https://api.xiaomimimo.com/v1"
    assert settings.effective_thinking == "disabled"
    assert settings.effective_reasoning_effort is None
    assert settings.effective_max_output_tokens == 8192
    assert settings.provider_package_versions == {}
    # MiMo is the default; legacy model settings remain available.
    default = Settings(_env_file=None)
    assert default.provider == "mimo" and default.model == "deepseek-v4-pro"


def test_mimo_environment_is_independent_from_deepseek_and_codex(monkeypatch):
    for name, value in {
        "HARNESS_PROVIDER": "mimo", "MIMO_API_KEY": SECRET, "MIMO_MODEL": "mimo-fixture",
        "MIMO_BASE_URL": "https://mimo.example/v1/", "MIMO_THINKING": "enabled",
        "AGENT_MAX_OUTPUT_TOKENS": "4096", "DEEPSEEK_API_KEY": "deepseek-only-secret",
        "DEEPSEEK_MODEL": "deepseek-fixture", "DEEPSEEK_THINKING": "disabled",
        "DEEPSEEK_REASONING_EFFORT": "max", "OPENAI_API_KEY": "openai-only-secret",
        "OPENAI_BASE_URL": "https://codex.example/v1", "CODEX_MODEL": "codex-fixture",
        "CODEX_REASONING_EFFORT": "high",
    }.items():
        monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)
    assert settings.mimo_api_key.get_secret_value() == SECRET
    assert settings.effective_model == "mimo-fixture"
    assert settings.provider_endpoint == "https://mimo.example/v1"
    assert settings.effective_thinking == "enabled" and settings.effective_reasoning_effort is None
    assert settings.effective_max_output_tokens == 4096
    assert SECRET not in repr(settings)
    report = metadata(settings)
    assert report["provider"] == "mimo" and report["model"] == "mimo-fixture"
    assert report["thinking"] == "enabled" and report["reasoning_effort"] is None
    assert report["max_output_tokens"] == 4096
    assert "secret" not in json.dumps(report)


def test_mimo_never_uses_another_providers_api_key(monkeypatch):
    for name in ["DEEPSEEK_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY"]:
        monkeypatch.setenv(name, "unrelated-provider-secret")
    assert config().mimo_api_key.get_secret_value() == ""


def test_mimo_metadata_does_not_inspect_optional_codex_packages(monkeypatch):
    def forbidden_lookup(_):
        raise AssertionError("MiMo does not depend on Codex packages")

    monkeypatch.setattr(config_module, "version", forbidden_lookup)
    assert metadata(config())["provider_package_versions"] == {}


@pytest.mark.parametrize("endpoint", [
    "http://api.example/v1", "https://user:private-fixture@example.com/v1",
    "https://example.com/v1?api_key=private-fixture", "https://example.com/v1#private-fixture",
    "missing-scheme", "",
])
def test_mimo_rejects_unsafe_endpoints_without_echoing_inputs(endpoint):
    with pytest.raises(ValueError) as raised:
        config(mimo_base_url=endpoint)
    assert "private-fixture" not in str(raised.value)


@pytest.mark.parametrize("endpoint", ["https://api.example/v1", "http://localhost:8000/v1",
                                     "http://127.0.0.1:8000/v1", "http://[::1]:8000/v1"])
def test_mimo_accepts_https_and_localhost_endpoints(endpoint):
    assert config(mimo_base_url=endpoint + "/").provider_endpoint == endpoint


@pytest.mark.parametrize("thinking", ["auto", "low", "", True])
def test_mimo_thinking_rejects_unsupported_modes(thinking):
    with pytest.raises(ValueError):
        config(mimo_thinking=thinking)


@pytest.mark.parametrize("field,value", [
    ("thinking", None), ("thinking", ""), ("model", ""), ("provider_endpoint", None),
    ("max_output_tokens", None), ("max_output_tokens", 0), ("reasoning_effort", ""),
])
def test_mimo_comparison_retains_required_model_thinking_endpoint_and_budget(field, value):
    parameters = {**metadata(config()), field: value}
    with pytest.raises(ValueError):
        comparison_configuration({"configuration": parameters,
                                  "config_sha256": canonical_sha256(parameters)})


def test_deepseek_comparison_still_requires_reasoning_effort():
    parameters = metadata(Settings(_env_file=None, provider="deepseek"))
    parameters["reasoning_effort"] = None
    with pytest.raises(ValueError, match="reasoning_effort"):
        comparison_configuration({"configuration": parameters,
                                  "config_sha256": canonical_sha256(parameters)})


def test_codex_comparison_still_requires_explicit_model_and_reasoning():
    for overrides, error in [({"codex_model": ""}, "CODEX_MODEL"), ({"codex_model": "codex-fixture"}, "CODEX_REASONING_EFFORT")]:
        parameters = metadata(Settings(_env_file=None, provider="openai-codex", **overrides))
        with pytest.raises(ValueError, match=error):
            comparison_configuration({"configuration": parameters,
                                      "config_sha256": canonical_sha256(parameters)})


def test_mimo_plan_and_completed_report_are_comparable_without_live_inference(tmp_path):
    source = tmp_path / "dataset.json"
    source.write_text(json.dumps({
        "dataset_id": "mimo-offline-fixture",
        "meetings": [{"meeting_id": "meeting-1", "title": "Launch ownership",
                      "visibility": "synthetic", "meeting_date": "2026-10-07",
                      "transcript": "Dana owns the launch."}],
        "cases": [{"case_id": "case-1", "meeting_id": "meeting-1", "question": "Who owns the launch?",
                   "expected": {"type": "answer", "required_facts": ["Dana owns the launch."],
                                "gold_quotes": ["Dana owns the launch."]}}],
    }))
    settings = config(mimo_api_key=SECRET, data_dir=tmp_path / "runtime")
    output = tmp_path / "report.json"

    def forbidden_factory(_):
        raise AssertionError("Plan-only must not create inference clients")

    planned = run_evaluation(source, output, settings, plan_only=True,
                             model_factory=forbidden_factory, retriever_factory=forbidden_factory,
                             progress=lambda _: None)
    assert planned["cases"] == [] and planned["planned_runs"] == 1
    assert planned["configuration"]["provider"] == "mimo"
    assert planned["configuration"]["reasoning_effort"] is None
    assert comparison_configuration(planned) == planned["configuration"]
    assert not (tmp_path / "runtime").exists()

    class OfflineMimoModel(FakeModel):
        def complete(self, stage, payload):
            value, usage = super().complete(stage, payload)
            return value, {**usage, "provider": "mimo", "model": settings.effective_model,
                           "configured_thinking": settings.effective_thinking,
                           "effective_thinking": settings.effective_thinking}

    report = run_evaluation(source, output, settings, resume=True,
                            model_factory=lambda _: OfflineMimoModel(), progress=lambda _: None)
    assert report["complete"] and report["cases"][0]["status"] == "completed"
    assert SECRET not in output.read_text()
    row = report["cases"][0]
    digest = canonical_sha256(report)
    review = _template(row, "review-1", digest)
    review.update(reviewer_type="agent", reviewer_id="offline-reviewer", overall="full",
                  status_appropriate=True, response_is_abstention=False, reason="Scripted fixture review.")
    for fact in review["facts"]:
        fact.update(covered=True, reason="Fixture fact.")
    for claim in review["claims"]:
        claim.update(correct=True, grounded=True, reason="Fixture claim.")
    for citation in review["citations"]:
        citation.update(entails=True, reason="Fixture citation.")
    annotations = import_annotations(report, [review], {
        "schema_version": 1, "report_sha256": digest, "entries": [{
            "review_id": "review-1", "evaluation_id": row["evaluation_id"],
            "output_fingerprint": output_fingerprint(row),
        }],
    }, reviewer_type="agent", reviewer_id="offline-reviewer")
    comparison = compare_evaluations(report, copy.deepcopy(report), annotations, copy.deepcopy(annotations),
                                     iterations=200)
    assert comparison["comparability_checks"]["passed"] is True
