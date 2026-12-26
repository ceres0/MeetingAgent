"""Post-pilot hardening: one writer per artifact and broader frozen inputs.

The corresponding production patch is prepared separately while a live pilot
uses its frozen code. These tests can run against an isolated patched checkout.
"""

import fcntl
import hashlib
import json
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from meeting_agent import journey_evaluation as runner
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data/eval/journey-v1.json"
EXTRA_FROZEN = ("scripts/evaluate_journeys.py", "scripts/evaluate_product_journeys.py", "pyproject.toml", "uv.lock")


@contextmanager
def external_writer(directory):
    directory.mkdir(parents=True, exist_ok=True)
    ready = directory / "external-lock-ready"
    child = subprocess.Popen([
        sys.executable, "-c",
        "import fcntl,sys; from pathlib import Path; "
        "lock=open(sys.argv[1],'a+b'); fcntl.flock(lock,fcntl.LOCK_EX); "
        "Path(sys.argv[2]).write_text('ready'); sys.stdin.readline()",
        str(directory / ".journey-evaluation.lock"), str(ready),
    ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            if child.poll() is not None:
                pytest.fail("offline lock-holder exited unexpectedly")
            time.sleep(.01)
        assert ready.exists(), "offline lock-holder did not start"
        yield
    finally:
        child.communicate("release\n", timeout=5)
        assert child.returncode == 0


def settings():
    return Settings(_env_file=None, provider="mimo", retrieval_mode="bm25", jev_mode="off")


def test_second_process_is_rejected_before_report_budget_or_model_creation(tmp_path, monkeypatch):
    output = tmp_path / "output"
    constructors = []

    def model_factory(*_args):
        constructors.append(True)
        pytest.fail("a competing writer reached model creation")

    monkeypatch.setattr(runner, "make_model", model_factory)
    with external_writer(output):
        with pytest.raises(ValueError, match="another process"):
            runner.run_journey_evaluation(DATASET, output, settings(), fake=False,
                                          arms=("direct",), case_ids=["JV01"], repetitions=1)
        assert constructors == []
        assert not (output / "report.json").exists()
        assert not (output / "budget.db").exists()
        assert not (output / "model-calls.json").exists()


def test_competing_resume_cannot_rewrite_existing_report(tmp_path):
    output = tmp_path / "output"
    runner.run_journey_evaluation(DATASET, output, settings(), fake=True, plan_only=True,
                                  arms=("direct",), case_ids=["JV01"], repetitions=1)
    before = (output / "report.json").read_bytes()
    with external_writer(output):
        with pytest.raises(ValueError, match="another process"):
            runner.run_journey_evaluation(DATASET, output / ".", settings(), fake=True,
                                          resume=True, plan_only=True, arms=("direct",),
                                          case_ids=["JV01"], repetitions=1)
        assert (output / "report.json").read_bytes() == before


def test_lock_is_released_after_failure_before_model_invocation(tmp_path):
    output = tmp_path / "output"
    with pytest.raises(FileNotFoundError):
        runner.run_journey_evaluation(tmp_path / "missing-dataset.json", output, settings(), plan_only=True)
    with (output / ".journey-evaluation.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(lock, fcntl.LOCK_UN)
    report = runner.run_journey_evaluation(DATASET, output, settings(), plan_only=True,
                                           arms=("direct",), case_ids=["JV01"], repetitions=1)
    assert report["status"] == "planned"


@pytest.fixture
def frozen_root(tmp_path, monkeypatch):
    # Changing a copied CLI/lockfile must invalidate resume without touching the
    # actual repository or the live pilot's source files and dependencies.
    shadow = tmp_path / "source-fixture"
    for original in [*sorted((ROOT / "src/meeting_agent").glob("*.py")),
                     *(ROOT / name for name in EXTRA_FROZEN)]:
        target = shadow / original.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(original.read_bytes())
    monkeypatch.setattr(runner, "ROOT", shadow)
    return shadow


def test_plan_freezes_and_copies_cli_project_and_dependency_lock(tmp_path, frozen_root):
    output = tmp_path / "frozen"
    report = runner.run_journey_evaluation(DATASET, output, settings(), fake=True, plan_only=True,
                                           arms=("direct",), case_ids=["JV01"], repetitions=1)
    for name in EXTRA_FROZEN:
        expected = hashlib.sha256((frozen_root / name).read_bytes()).hexdigest()
        assert report["manifest"]["source_sha256"][name] == expected
        assert (output / "source" / name).read_bytes() == (frozen_root / name).read_bytes()


@pytest.mark.parametrize("changed", EXTRA_FROZEN)
def test_changed_frozen_entry_or_dependencies_reject_resume_before_calls(tmp_path, frozen_root, changed):
    output = tmp_path / "frozen"
    runner.run_journey_evaluation(DATASET, output, settings(), fake=True, plan_only=True,
                                  arms=("direct",), case_ids=["JV01"], repetitions=1)
    before = (output / "report.json").read_bytes()
    target = frozen_root / changed
    target.write_text(target.read_text() + "\n# changed isolated reproducibility input\n")

    class NoCalls(FakeModel):
        def complete(self, *_args):
            pytest.fail("changed frozen dependency reached generation")

    with pytest.raises(ValueError, match="cannot resume"):
        runner.run_journey_evaluation(DATASET, output, settings(), fake=True, model=NoCalls(), resume=True,
                                      arms=("direct",), case_ids=["JV01"], repetitions=1)
    assert (output / "report.json").read_bytes() == before
    assert not (output / "model-calls.json").exists()
    assert json.loads(before)["trials"] == []


@pytest.mark.parametrize("change", [
    {"max_model_calls": 111}, {"scan_window_chars": 2048}, {"scan_overlap_chars": 120},
    {"context_packing": "coverage"}, {"retrieval_candidates": 21},
    {"max_output_chars_per_call": 32000}, {"linked_parent_selection": True},
])
def test_changed_effective_pipeline_settings_reject_resume_before_calls(tmp_path, change):
    output = tmp_path / "frozen-settings"
    original_settings = settings()
    runner.run_journey_evaluation(DATASET, output, original_settings, fake=True, plan_only=True,
                                  arms=("workflow",), case_ids=["JV05"], repetitions=1)
    original = (output / "report.json").read_bytes()

    class NoCalls(FakeModel):
        def complete(self, *_args):
            pytest.fail("changed effective settings reached generation")

    with pytest.raises(ValueError, match="cannot resume"):
        runner.run_journey_evaluation(DATASET, output, original_settings.model_copy(update=change),
                                      fake=True, model=NoCalls(), resume=True, arms=("workflow",),
                                      case_ids=["JV05"], repetitions=1)
    assert (output / "report.json").read_bytes() == original
    assert not (output / "budget.db").exists()
    assert not (output / "model-calls.json").exists()


def test_safe_configuration_records_effective_limits_versions_and_only_endpoint_hashes():
    value = Settings(_env_file=None, provider="mimo", api_key="private-deepseek-key",
                     mimo_api_key="private-mimo-key", qdrant_api_key="private-vector-key",
                     api_tokens={"alpha": "private-workspace-key-123456"},
                     mimo_base_url="https://model.example.test/v1", ollama_url="https://embed.example.test",
                     qdrant_url="https://vectors.example.test", max_model_calls=111, scan_window_chars=2048)
    configuration = runner.safe_configuration(value, fake=False)
    assert configuration["workflow_options"]["max_model_calls"] == 111
    assert configuration["workflow_options"]["scan_window_chars"] == 2048
    assert configuration["workflow_options"]["refactor_enabled"] is True
    assert configuration["context_packing"] == value.context_packing
    for name in ("provider_endpoint", "ollama_url", "qdrant_url"):
        assert name not in configuration
        endpoint = getattr(value, name)
        assert configuration[name + "_sha256"] == hashlib.sha256(endpoint.encode()).hexdigest()
    serialized = json.dumps(configuration)
    for forbidden in ("private-deepseek-key", "private-mimo-key", "private-vector-key", "private-workspace-key-123456",
                      "model.example.test", "embed.example.test", "vectors.example.test"):
        assert forbidden not in serialized
    versions = configuration["runtime_versions"]
    assert versions["python"] and versions["implementation"]
    assert versions["packages"]["langgraph"] != "not-installed"
    assert versions["packages"]["httpx"] != "not-installed"


def test_public_snapshot_verifier_keeps_older_manifest_and_report_unchanged(tmp_path):
    original = b"# prior frozen implementation\n"
    source = tmp_path / "source/src/meeting_agent/old.py"
    source.parent.mkdir(parents=True)
    source.write_bytes(original)
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps({"manifest": {"source_sha256": {
        "src/meeting_agent/old.py": hashlib.sha256(original).hexdigest(),
    }}}))
    report_bytes = report_path.read_bytes()
    first = runner.verify_frozen_snapshot(tmp_path)
    assert first == runner.verify_frozen_snapshot(tmp_path)
    assert first["status"] == "verified" and first["files_checked"] == 1
    assert report_path.read_bytes() == report_bytes
    source.write_bytes(b"tampered")
    assert runner.verify_frozen_snapshot(tmp_path)["status"] == "mismatch"
    source.unlink()
    missing = runner.verify_frozen_snapshot(tmp_path)
    assert missing["status"] == "mismatch" and missing["checks"][0]["observed_sha256"] is None


def test_snapshot_tampering_blocks_resume_before_model_calls(tmp_path):
    output = tmp_path / "snapshot"
    runner.run_journey_evaluation(DATASET, output, settings(), fake=True, plan_only=True,
                                  arms=("direct",), case_ids=["JV01"], repetitions=1)
    before = (output / "report.json").read_bytes()
    (output / "source/scripts/evaluate_journeys.py").write_text("changed frozen entry point")

    class NoCalls(FakeModel):
        def complete(self, *_args):
            pytest.fail("damaged archive reached generation")

    with pytest.raises(ValueError, match="archived snapshot"):
        runner.run_journey_evaluation(DATASET, output, settings(), fake=True, model=NoCalls(),
                                      resume=True, arms=("direct",), case_ids=["JV01"], repetitions=1)
    assert (output / "report.json").read_bytes() == before


@pytest.mark.parametrize("path", ["../outside.py", "/absolute.py"])
def test_snapshot_verifier_rejects_paths_outside_archive(tmp_path, path):
    (tmp_path / "report.json").write_text(json.dumps({"manifest": {"source_sha256": {path: "a" * 64}}}))
    with pytest.raises(ValueError, match="relative path"):
        runner.verify_frozen_snapshot(tmp_path)
