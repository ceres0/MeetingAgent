"""Offline integration of durable evaluation attempts and their archive hooks.

FakeModel exercises orchestration only; these are not semantic quality measurements.
All mutable runtime, staging, report and archive paths are isolated under tmp_path.
"""

import hashlib
import json
import runpy
import sys
from collections import Counter
from pathlib import Path

import pytest

import meeting_agent.agent_evaluation as evaluation_module
from meeting_agent.agent_evaluation import SOURCE_FILES, canonical_sha256, run_evaluation
from meeting_agent.config import Settings
from meeting_agent.evaluation_archive import archive_evaluation
from meeting_agent.provider import FakeModel


def _scenario(tmp_path, count=2):
    transcript = "项目决定：完成发布验收。行动：提交验收报告；负责人：王芳；截止：2026-09-20。"
    data = {
        "dataset_id": "archive-integration-fixture-v1", "human_verified": False,
        "annotation_provenance": "synthetic integration fixture; not semantic gold",
        "meetings": [{"meeting_id": "meeting-a", "group_id": "group-a", "visibility": "synthetic",
                      "split": "regression", "title": "发布验收", "meeting_date": "2026-09-14",
                      "transcript": transcript}],
        "cases": [{"case_id": f"case-{i}", "meeting_id": "meeting-a", "mode": "qa",
                   "question": f"发布验收有什么决定？第{i}次核验。",
                   "expected": {"type": "answer", "required_facts": ["完成发布验收"],
                                "gold_quotes": ["项目决定：完成发布验收。"]}}
                  for i in range(count)],
    }
    source = tmp_path / "dataset.json"
    source.write_text(json.dumps(data, ensure_ascii=False))
    return {
        "source": source, "output": tmp_path / "report.json",
        "settings": Settings(_env_file=None, provider="fake", data_dir=tmp_path / "data"),
        "options": {"fake": True, "modes": ("bm25",), "max_cases": count, "max_runs": count,
                    "runtime_dir": tmp_path / "runtime", "archive_round_id": "archive-integration",
                    "archive_change_note": "Synthetic archive integration; no semantic claims",
                    "archive_root": tmp_path / "archives",
                    "archive_summary_root": tmp_path / "summaries"},
    }


def _run(scenario, **overrides):
    return run_evaluation(scenario["source"], scenario["output"], scenario["settings"],
                          **{**scenario["options"], "progress": lambda _: None, **overrides})


def _private_versions(scenario):
    options = scenario["options"]
    return sorted((options["archive_root"] / options["archive_round_id"] / "revisions").glob("[0-9]*"))


def _manifest(version):
    return json.loads((version / "manifest.json").read_text())


class CountingModel(FakeModel):
    def __init__(self, calls):
        self.calls = calls

    def complete(self, stage, payload):
        self.calls.append((stage, payload.get("question")))
        return super().complete(stage, payload)


def test_wrapper_archives_completed_fake_run_with_exact_source_and_environment(tmp_path):
    scenario = _scenario(tmp_path, count=1)
    report = _run(scenario)
    versions = _private_versions(scenario)
    assert report["complete"] and len(versions) == 2
    assert _manifest(versions[0])["status"] == "planned"
    version = versions[-1]
    manifest = _manifest(version)
    assert manifest["status"] == "completed"
    assert manifest["evaluation_mode"] == "fake_workflow_only"
    assert manifest["review_status"] == "review_incomplete"
    assert manifest["source_snapshot_status"] == "verified"
    assert (version / "report.json").read_bytes() == scenario["output"].read_bytes()
    assert (version / "dataset.json").read_bytes() == scenario["source"].read_bytes()
    assert {path.name for path in (version / "source").iterdir()} == set(SOURCE_FILES)
    for name, digest in report["source_sha256"].items():
        assert hashlib.sha256((version / "source" / name).read_bytes()).hexdigest() == digest
    assert "evaluation_archive.py" in report["source_sha256"]
    assert "evaluation_review.py" in report["source_sha256"]
    environment = json.loads((version / "attachments/environment.json").read_text())
    assert environment["python"] and environment["packages"]["langgraph"]
    summary = scenario["options"]["archive_summary_root"] / "archive-integration/revisions" / version.name
    assert json.loads((summary / "manifest.json").read_text()) == manifest
    assert (summary / "CHANGELOG.md").is_file()


def test_plan_only_then_same_round_resume_appends_completed_revision(tmp_path):
    scenario = _scenario(tmp_path)
    calls = []
    options = {"model_factory": lambda _: CountingModel(calls)}
    planned = _run(scenario, plan_only=True, **options)
    first = _private_versions(scenario)[0]
    frozen = (first / "manifest.json").read_bytes()
    assert planned["stop_reason"] == "plan_only" and calls == []
    assert _manifest(first)["status"] == "planned"
    assert _manifest(first)["metrics"]["overall"]["missing_runs"] == 2
    completed = _run(scenario, resume=True, **options)
    versions = _private_versions(scenario)
    assert completed["complete"] and len(versions) >= 2 and calls
    assert _manifest(versions[-1])["status"] == "completed"
    assert all(_manifest(version)["identity_sha256"] == _manifest(first)["identity_sha256"]
               for version in versions)
    assert all(_manifest(version)["status"] == "planned" for version in versions[:-1])
    assert (first / "manifest.json").read_bytes() == frozen


def test_keyboard_interrupt_archives_failed_partial_then_resume_skips_recorded_calls(tmp_path):
    scenario = _scenario(tmp_path)
    calls = []
    model_factory = lambda _: CountingModel(calls)  # noqa: E731

    def interrupt_after_first_record(message):
        if json.loads(message).get("completed") == 1:
            raise KeyboardInterrupt("Simulated interruption after durable first result")

    with pytest.raises(KeyboardInterrupt, match="durable first result"):
        _run(scenario, model_factory=model_factory, progress=interrupt_after_first_record)
    partial = json.loads(scenario["output"].read_text())
    assert not partial["complete"] and len(partial["cases"]) == 1
    first_row = partial["cases"][0]
    first_calls = Counter(calls)
    interrupted_versions = _private_versions(scenario)
    assert _manifest(interrupted_versions[0])["status"] == "planned"
    failed_version = interrupted_versions[-1]
    frozen_report = (failed_version / "report.json").read_bytes()
    assert _manifest(failed_version)["status"] == "failed"
    assert _manifest(failed_version)["execution_complete"] is False
    assert _manifest(failed_version)["metrics"]["overall"]["missing_runs"] == 1
    assert json.loads((failed_version / "attempt-error.json").read_text()) == {"failure_reason": "KeyboardInterrupt"}
    assert frozen_report == scenario["output"].read_bytes()
    completed = _run(scenario, model_factory=model_factory, resume=True)
    versions = _private_versions(scenario)
    assert completed["complete"] and len(versions) > len(interrupted_versions)
    assert versions[:len(interrupted_versions)] == interrupted_versions
    assert completed["cases"][0] == first_row
    assert all(Counter(calls)[key] == count for key, count in first_calls.items())
    assert len(calls) > sum(first_calls.values())
    assert {question for _, question in calls} == {row["question"] for row in completed["cases"]}
    assert (failed_version / "report.json").read_bytes() == frozen_report
    assert _manifest(versions[-1])["status"] == "completed"


def test_resuming_completed_report_is_archive_idempotent_without_new_model_calls(tmp_path):
    scenario = _scenario(tmp_path, count=1)
    calls = []
    model_factory = lambda _: CountingModel(calls)  # noqa: E731
    completed = _run(scenario, model_factory=model_factory)
    before_calls = list(calls)
    versions_before = _private_versions(scenario)
    frozen = {file: file.read_bytes() for version in versions_before
              for file in version.rglob("*") if file.is_file()}
    messages = []
    resumed = _run(scenario, model_factory=model_factory, resume=True, progress=messages.append)
    assert resumed == completed and calls == before_calls
    assert _private_versions(scenario) == versions_before
    assert all(file.read_bytes() == raw for file, raw in frozen.items())
    archived = [json.loads(message)["archive"] for message in messages if "archive" in json.loads(message)]
    assert archived and all(item["created"] is False for item in archived)
    assert all(item["revision_id"] == versions_before[-1].name for item in archived)


@pytest.mark.parametrize("link_level", ["archive_root", "staging", "round", "fingerprint", "source", "environment"])
def test_source_staging_symlinks_are_rejected_before_any_model_call(tmp_path, link_level):
    scenario = _scenario(tmp_path, count=1)
    root = scenario["options"]["archive_root"]
    source_dir = Path(evaluation_module.__file__).parent
    fingerprint = canonical_sha256({name: hashlib.sha256((source_dir / name).read_bytes()).hexdigest()
                                    for name in SOURCE_FILES})
    staging = root / ".staging" / "archive-integration" / fingerprint
    target = {"archive_root": root, "staging": root / ".staging", "round": staging.parent,
              "fingerprint": staging, "source": staging / SOURCE_FILES[0],
              "environment": staging / "environment.json"}[link_level]
    outside = tmp_path / "outside"
    outside.mkdir()
    target.parent.mkdir(parents=True, exist_ok=True)
    destination = outside
    if link_level in {"source", "environment"}:
        destination = outside / target.name
        destination.write_text("unchanged sentinel")
    target.symlink_to(destination, target_is_directory=destination.is_dir())
    calls = []
    with pytest.raises(ValueError, match="symbolic link"):
        _run(scenario, model_factory=lambda _: CountingModel(calls))
    assert calls == [] and not scenario["output"].exists()
    if destination.is_file():
        assert destination.read_text() == "unchanged sentinel"
    else:
        assert list(outside.iterdir()) == []


def test_cli_default_hook_derives_round_id_and_creates_archive_without_opt_in(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path, count=1)
    script = Path(__file__).parents[1] / "scripts/validate_model.py"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HARNESS_PROVIDER", "fake")
    monkeypatch.setenv("AGENT_DATA_DIR", str(tmp_path / "cli-data"))
    monkeypatch.setattr(sys, "argv", [str(script), str(scenario["source"]), "--output", str(scenario["output"]),
        "--fake", "--max-cases", "1", "--max-runs", "1", "--runtime-dir", str(tmp_path / "cli-runtime"),
        "--archive-root", str(scenario["options"]["archive_root"]),
        "--archive-summary-root", str(scenario["options"]["archive_summary_root"])])
    with pytest.raises(SystemExit) as outcome:
        runpy.run_path(str(script), run_name="__main__")
    assert outcome.value.code == 0
    expected_round = "eval-" + hashlib.sha256(str(scenario["output"].resolve()).encode()).hexdigest()[:16]
    versions = sorted((scenario["options"]["archive_root"] / expected_round / "revisions").glob("[0-9]*"))
    assert len(versions) == 2 and _manifest(versions[0])["status"] == "planned"
    private = versions[-1]
    public = scenario["options"]["archive_summary_root"] / expected_round / "revisions" / private.name
    manifest = _manifest(private)
    assert manifest["round_id"] == expected_round and manifest["status"] == "completed"
    assert manifest["evaluation_mode"] == "fake_workflow_only"
    assert manifest["change_note"] == "未声明相对上一轮的改动；以本轮冻结源码和配置为准。"
    assert (public / "CHANGELOG.md").is_file()
    assert json.loads((private / "report.json").read_text())["runtime_dir"] == str(tmp_path / "cli-runtime")


def test_archived_plan_is_sealed_before_constructing_or_calling_model(tmp_path):
    scenario = _scenario(tmp_path, count=1)
    calls = []
    factory_calls = []

    def factory(_):
        factory_calls.append(True)
        versions = _private_versions(scenario)
        assert len(versions) == 1
        manifest = _manifest(versions[0])
        assert manifest["status"] == "planned"
        assert manifest["metrics"]["overall"]["observed_runs"] == 0
        assert (versions[0] / "report.json").read_bytes() != b""
        return CountingModel(calls)

    completed = _run(scenario, model_factory=factory)
    assert completed["complete"] and factory_calls == [True] and calls
    assert [_manifest(version)["status"] for version in _private_versions(scenario)] == ["planned", "completed"]


@pytest.mark.parametrize("changed_input", ["dataset", "configuration", "source", "output"])
def test_reused_round_rejects_changed_input_before_any_new_model_factory_or_call(tmp_path, monkeypatch, changed_input):
    scenario = _scenario(tmp_path, count=1)
    _run(scenario)
    old_versions = _private_versions(scenario)
    frozen = {file: file.read_bytes() for version in old_versions
              for file in version.rglob("*") if file.is_file()}
    if changed_input == "output":
        scenario["output"] = tmp_path / "different-output.json"
        scenario["options"]["runtime_dir"] = tmp_path / "different-runtime"
    else:
        # A lost working report must not bypass the existing round's frozen input
        # identity. Only the expendable working copy is removed, never the archive.
        scenario["output"].unlink()
        if changed_input == "dataset":
            data = json.loads(scenario["source"].read_text())
            data["meetings"][0]["title"] = "更改后的验收会议标题"
            scenario["source"].write_text(json.dumps(data, ensure_ascii=False))
        elif changed_input == "configuration":
            scenario["settings"] = scenario["settings"].model_copy(update={"max_context_chars": 6800})
        elif changed_input == "source":
            copied_source = tmp_path / "changed-source"
            copied_source.mkdir()
            original_source = Path(evaluation_module.__file__).parent
            for name in SOURCE_FILES:
                (copied_source / name).write_bytes((original_source / name).read_bytes())
            prompts = copied_source / "prompts.py"
            prompts.write_text(prompts.read_text() + "\n# changed source fixture\n")
            monkeypatch.setattr(evaluation_module, "__file__", str(copied_source / "agent_evaluation.py"))
    factory_calls, calls = [], []

    def factory(_):
        factory_calls.append(True)
        return CountingModel(calls)

    with pytest.raises(ValueError):
        _run(scenario, model_factory=factory)
    assert factory_calls == [] and calls == []
    assert _private_versions(scenario) == old_versions
    assert all(file.read_bytes() == raw for file, raw in frozen.items())


def test_library_without_archive_remains_single_session_and_does_not_create_archive_roots(tmp_path):
    scenario = _scenario(tmp_path, count=1)
    scenario["options"].pop("archive_round_id")
    scenario["options"].pop("archive_change_note")
    calls, factory_calls = [], []

    def factory(_):
        factory_calls.append(True)
        assert not scenario["options"]["archive_root"].exists()
        assert not scenario["options"]["archive_summary_root"].exists()
        return CountingModel(calls)

    completed = _run(scenario, model_factory=factory)
    assert completed["complete"] and len(completed["sessions"]) == 1
    assert factory_calls == [True] and calls
    assert not scenario["options"]["archive_root"].exists()
    assert not scenario["options"]["archive_summary_root"].exists()


def test_manually_archived_round_without_runner_origin_cannot_generate_again(tmp_path):
    scenario = _scenario(tmp_path, count=1)
    report = run_evaluation(scenario["source"], scenario["output"], scenario["settings"],
                            fake=True, plan_only=True, max_cases=1, max_runs=1,
                            runtime_dir=scenario["options"]["runtime_dir"], progress=lambda _: None)
    assert not report["complete"]
    archive_evaluation(scenario["output"], scenario["source"],
                       round_id=scenario["options"]["archive_round_id"], change_note="Manual historic import",
                       archive_root=scenario["options"]["archive_root"],
                       summary_root=scenario["options"]["archive_summary_root"])
    before = _private_versions(scenario)
    factory_calls, calls = [], []

    def factory(_):
        factory_calls.append(True)
        return CountingModel(calls)

    with pytest.raises(ValueError, match="origin|new round"):
        _run(scenario, model_factory=factory, resume=True)
    assert factory_calls == [] and calls == []
    assert _private_versions(scenario) == before


def test_runner_origin_is_immutable_and_symlink_origin_is_rejected(tmp_path):
    scenario = _scenario(tmp_path, count=1)
    _run(scenario, plan_only=True)
    origin = scenario["options"]["archive_root"] / "archive-integration/producer-origin.json"
    frozen = origin.read_bytes()
    value = json.loads(frozen)
    assert str(scenario["output"].resolve()) in value.values()
    _run(scenario, resume=True)
    assert origin.read_bytes() == frozen
    outside = tmp_path / "external-origin.json"
    outside.write_bytes(frozen)
    origin.unlink()
    origin.symlink_to(outside)
    calls = []
    with pytest.raises(ValueError, match="symbolic link|symlink"):
        _run(scenario, resume=True, model_factory=lambda _: CountingModel(calls))
    assert calls == [] and outside.read_bytes() == frozen


def test_additional_archive_revision_does_not_claim_additional_generation_usage(tmp_path):
    scenario = _scenario(tmp_path, count=1)
    calls = []
    _run(scenario, model_factory=lambda _: CountingModel(calls))
    before_calls = list(calls)
    completed = _private_versions(scenario)[-1]
    initial = _manifest(completed)
    updated = archive_evaluation(scenario["output"], scenario["source"],
        round_id=scenario["options"]["archive_round_id"],
        change_note=scenario["options"]["archive_change_note"],
        archive_root=scenario["options"]["archive_root"],
        summary_root=scenario["options"]["archive_summary_root"],
        source_snapshot=completed / "source", effect_note="Additional review bookkeeping; no generation")
    additional = json.loads(Path(updated["manifest_path"]).read_text())
    assert calls == before_calls
    assert additional["metrics"]["overall"]["usage"] == initial["metrics"]["overall"]["usage"]
    for manifest in [initial, additional]:
        assert manifest["generation_accounting"]["archive_operation_generation_calls"] == 0
        assert manifest["generation_accounting"]["usage_aggregation_scope"] == "cumulative_for_report"
