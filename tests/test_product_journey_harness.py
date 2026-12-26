"""Validate executable journey evidence, including failure and offline boundaries."""

import importlib.util
import json
import os
import socket
from collections import Counter
from pathlib import Path
from uuid import uuid4

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "evaluate_product_journeys.py"
CASE_NAMES = {"ready", "needsownerhumanrepair", "cancel_stale", "nextmeeting", "feishu_unknown"}


@pytest.fixture(scope="module")
def harness():
    spec = importlib.util.spec_from_file_location("product_journey_harness_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def executed_report(harness):
    # All assertions below share one real five-case ASGI/SQLite/worker execution.
    return harness.run_journeys()


def test_report_contains_executed_evidence_for_every_named_case(executed_report):
    report = executed_report
    assert report["artifact_type"] == "executed_offline_product_journeys"
    assert report["counts"] == {"total": 5, "passed": 5, "failed": 0}
    assert report["evidence_labels"] == ["engineering", "scripted_user_proxy"]
    assert report["limitations"]
    assert "scripts/evaluate_product_journeys.py" in report["source_manifest"]
    assert report["source_changed_during_run"] == (report["source_manifest"] != report["source_manifest_after"])
    assert {case["name"] for case in report["cases"]} == CASE_NAMES
    for case in report["cases"]:
        assert case["status"] == "passed" and case["failure"] is None, case["failure"]
        assert case["assertions"] and all(check["passed"] for check in case["assertions"])
        assert case["steps"] and case["mock_model_calls_by_stage"]["extract_window"] > 0
        assert case["synthetic_meeting_inputs"]
        assert all(source["transcript"] for source in case["synthetic_meeting_inputs"])
        assert any(step.get("method") == "POST" and step["path"].endswith("/analyze")
                   for step in case["steps"])
        assert case["snapshots"]["before"]["task_ids"] == []
        assert "after" in case["snapshots"]
        for snapshot_name in ("before", "after"):
            snapshot = case["snapshots"][snapshot_name]
            assert snapshot["task_ids"] == sorted(task["task_id"] for task in snapshot["tasks"])
            for task in snapshot["tasks"]:
                assert all(task[field] for field in ("meeting_id", "run_id", "project_id", "proposal_hash"))


def test_saved_task_identities_prove_approval_replay_and_cancellation(executed_report):
    cases = {case["name"]: case for case in executed_report["cases"]}
    ready = cases["ready"]["snapshots"]
    assert ready["after_failure"]["task_ids"] == ready["before_approval"]["task_ids"] == []
    assert len(ready["first_approval"]["task_ids"]) == 1
    assert ready["first_approval"]["task_ids"] == ready["repeated_approval"]["task_ids"] == ready["after"]["task_ids"]
    assert ready["after"]["tasks"][0]["owner"] == "王芳"
    repair = cases["needsownerhumanrepair"]["snapshots"]
    assert repair["needs_review"]["task_ids"] == []
    assert len(repair["repaired_and_approved"]["task_ids"]) == 1
    assert repair["repaired_and_approved"]["task_ids"] == repair["after"]["task_ids"]
    assert repair["after"]["tasks"][0]["approved"]["field_support"]["owner"]["origin"] == "human_override"
    cancelled = cases["cancel_stale"]
    assert all(snapshot["task_ids"] == [] for snapshot in cancelled["snapshots"].values())
    failures = [step for step in cancelled["steps"] if step.get("status") in {403, 409}]
    assert {step["response_error"] for step in failures} == {"proposal_revision_conflict", "run_terminal"}
    continuity = cases["nextmeeting"]["snapshots"]
    assert continuity["approved"]["task_ids"] == continuity["after"]["task_ids"]
    final_task = continuity["after"]["tasks"][0]
    assert final_task["status"] == "completed" and final_task["version"] == 3
    assert len(final_task["history"]) == 2
    assert final_task["approved"] == continuity["approved"]["tasks"][0]["approved"]


def test_unknown_delivery_evidence_proves_one_mocked_create_then_reconciliation(executed_report):
    case = next(case for case in executed_report["cases"] if case["name"] == "feishu_unknown")
    remote = case["snapshots"]["remote_delivery"]
    assert remote["status_before"] == "unknown" and remote["status_after"] == "succeeded"
    assert remote["remote_create_posts"] == 1 and remote["task_guid"]
    creates = [request for request in case["mock_outbound_requests"]
               if request["method"] == "POST" and request["path"] == "/open-apis/task/v2/tasks"]
    assert len(creates) == 1
    assert all(request["host"] == "open.feishu.cn" for request in case["mock_outbound_requests"])
    assert any(step.get("response_error") == "feishu_receipt_mismatch" for step in case["steps"])
    assert case["snapshots"]["approved"]["task_ids"] == case["snapshots"]["after"]["task_ids"]
    assert len(case["snapshots"]["after"]["task_ids"]) == 1


def test_scripted_user_counts_exclude_scheduler_dependent_polling(executed_report):
    for case in executed_report["cases"]:
        observed = Counter(step["kind"] for step in case["steps"])
        counts = case["counts"]
        assert counts["scripted_user_operations"] == observed["user_operation"] > 0
        assert counts["poll_requests"] == observed["poll"] > 0
        assert counts["verification_requests"] == observed["verification"] >= 2
        assert counts["http_requests"] == sum("method" in step for step in case["steps"])
        assert counts["http_requests"] == (
            counts["scripted_user_operations"] + counts["poll_requests"] + counts["verification_requests"]
        )
        assert counts["assertions_passed"] == len(case["assertions"])
        assert counts["assertions_failed"] == 0
        assert counts["http_checks_failed"] == 0


def test_failed_scenario_writes_nonzero_report_with_actual_partial_state(harness, monkeypatch, tmp_path):
    def fail_after_task_creation(rig):
        """Inject failure only after an actual HTTP approval has committed a task."""
        _, _, job, proposal = rig.setup_proposal()
        rig.approve(job["run_id"], proposal)
        rig.snapshot("just_before_failure")
        rig.check("injected post-commit assertion failure", False, {"stage": "after_approval"})

    monkeypatch.setitem(harness.CASES, "ready", (fail_after_task_creation, {}))
    output = tmp_path / "failed-evidence" / "report.json"
    assert harness.main(["--output", str(output), "--case", "ready"]) == 1
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["counts"] == {"total": 1, "passed": 0, "failed": 1}
    case = report["cases"][0]
    assert case["status"] == "failed" and case["failure"]["type"] == "AssertionError"
    assert "injected post-commit assertion failure" in case["failure"]["message"]
    assert case["counts"]["assertions_failed"] == 1
    assert case["snapshots"]["before"]["task_ids"] == []
    assert len(case["snapshots"]["after"]["task_ids"]) == 1
    assert case["snapshots"]["after"]["task_ids"] == case["snapshots"]["just_before_failure"]["task_ids"]
    assert "snapshot_error" not in case


def test_cli_refuses_existing_file_without_running_or_changing_it(harness, monkeypatch, tmp_path):
    output = tmp_path / "existing-report.json"
    original = b'{"existing_evidence":"keep exactly"}\n'
    output.write_bytes(original)

    def must_not_run(*_args, **_kwargs):
        pytest.fail("an existing report must be rejected before executing any journey")

    monkeypatch.setattr(harness, "run_journeys", must_not_run)
    with pytest.raises(SystemExit) as stopped:
        harness.main(["--output", str(output)])
    assert stopped.value.code == 2
    assert output.read_bytes() == original


def test_runner_ignores_generated_process_and_dotenv_secrets_then_restores_environment(harness, monkeypatch, tmp_path):
    process_secret, file_secret = "generated-process-" + uuid4().hex, "generated-file-" + uuid4().hex
    values = {
        "FEISHU_APP_SECRET": process_secret, "DEEPSEEK_API_KEY": process_secret,
        "HARNESS_PROVIDER": "invalid-generated-provider", "AGENT_API_TOKENS": "invalid-generated-json",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        f"DEEPSEEK_API_KEY={file_secret}\nFEISHU_APP_SECRET={file_secret}\nHARNESS_PROVIDER=invalid-dotenv-provider\n",
        encoding="utf-8",
    )

    def inspect_configuration(rig):
        rig.check("generated process settings are hidden", all(key not in os.environ for key in values))
        rig.check("model key is empty", rig.settings.api_key.get_secret_value() == "")
        rig.check("only the offline model is configured", rig.settings.provider == "fake")
        config = rig.request("GET", f"{harness.PREFIX}/config")
        rig.check("external credentials are absent", not config["feishu"]["configured"])

    monkeypatch.setitem(harness.CASES, "ready", (inspect_configuration, {}))
    case = harness.run_case("ready", tmp_path / "isolated-db")
    assert case["status"] == "passed", case["failure"]
    assert case["mock_outbound_requests"] == []
    assert all(os.environ[key] == value for key, value in values.items())
    encoded = json.dumps(case)
    assert process_secret not in encoded and file_secret not in encoded


@pytest.mark.parametrize("method", ["connect", "connect_ex"])
def test_runner_blocks_socket_attempt_before_any_real_network(harness, monkeypatch, tmp_path, method):
    escaped_attempts = []

    def outer_guard(_socket, address):
        escaped_attempts.append(address)
        raise AssertionError("test outer guard prevented a real connection")

    def try_socket(_rig):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
            getattr(connection, method)(("127.0.0.1", 9))

    # Even a broken harness cannot make a real connection during this test.
    monkeypatch.setattr(socket.socket, method, outer_guard)
    monkeypatch.setitem(harness.CASES, "ready", (try_socket, {}))
    case = harness.run_case("ready", tmp_path / "offline-db")
    assert case["status"] == "failed"
    assert case["failure"]["type"] == "AssertionError"
    assert case["failure"]["message"] == "real network forbidden"
    assert escaped_attempts == []
    assert set(case["snapshots"]) == {"before", "after"}


def test_context_cleanup_failure_cannot_be_counted_as_a_pass(harness, monkeypatch, tmp_path):
    original_exit = harness.JourneyRig.__exit__

    def fail_after_cleanup(rig, *exc):
        original_exit(rig, *exc)
        raise RuntimeError("injected cleanup failure")

    def successful_scenario(rig):
        project = rig.project()
        rig.check("project was created before cleanup failed", bool(project["project_id"]))

    monkeypatch.setattr(harness.JourneyRig, "__exit__", fail_after_cleanup)
    monkeypatch.setitem(harness.CASES, "ready", (successful_scenario, {}))
    report = harness.run_journeys(["ready"])
    assert report["counts"] == {"total": 1, "passed": 0, "failed": 1}
    case = report["cases"][0]
    assert case["status"] == "failed"
    assert case["failure"]["type"] == "RuntimeError"
    assert case["failure"]["message"] == "injected cleanup failure"
    assert case["counts"]["assertions_passed"] == 1
    assert case["counts"]["assertions_failed"] == 0
    assert set(case["snapshots"]) == {"before", "after"}


@pytest.mark.parametrize("kind", ["assertion", "http"])
def test_caught_failure_still_prevents_a_successful_report(harness, monkeypatch, tmp_path, kind):
    def wrongly_swallowed_failure(rig):
        try:
            if kind == "assertion":
                rig.check("failed even if caught by scenario", False)
            else:
                rig.request("GET", "/v1/product/config", scope=None, expected=200)
        except AssertionError:
            pass

    monkeypatch.setitem(harness.CASES, "ready", (wrongly_swallowed_failure, {}))
    report = harness.run_case("ready", tmp_path / kind)
    assert report["status"] == "failed"
    assert "contains failed checks" in report["failure"]["message"]
    assert report["counts"]["assertions_failed"] + report["counts"]["http_checks_failed"] == 1


@pytest.mark.parametrize("names", [[], ["ready", "ready"], ["unknown-case"]])
def test_invalid_case_selection_does_not_run_anything(harness, monkeypatch, names):
    monkeypatch.setattr(harness, "run_case", lambda *_args: pytest.fail("invalid selection must not run"))
    with pytest.raises(ValueError):
        harness.run_journeys(names)
