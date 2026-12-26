"""Runner freeze/resume/provenance checks using only local scripted models."""

import copy
import hashlib
import importlib.util
import json
import socket
from pathlib import Path

import pytest

from meeting_agent.config import Settings
from meeting_agent.evidence_units import resolve_model_draft
from meeting_agent.journey_evaluation import run_journey_evaluation
from meeting_agent.journey_metrics import canonical_sha256, summarize_journeys
from meeting_agent.journey_review import export_review
from meeting_agent.provider import FakeModel

DATASET = Path(__file__).resolve().parents[1] / "data/eval/journey-v1.json"
GOLD_MARKER = "GOLD_ONLY_FORBIDDEN_MARKER_NEVER_SEND_TO_MODEL"


class RecordingFake(FakeModel):
    def __init__(self):
        self.calls = []

    def complete(self, stage, payload):
        self.calls.append((stage, copy.deepcopy(payload)))
        return super().complete(stage, payload)


class ExhibitScriptedModel(RecordingFake):
    """Exercise real human editing with source-only deterministic test output."""

    def complete(self, stage, payload):
        if stage == "extract_window":
            self.calls.append((stage, copy.deepcopy(payload)))
            units = payload["evidence_units"]
            actions = []
            for phrase, title, owner, identifier in (
                ("展架数量核对必须", "展架数量核对", None, "racks"),
                ("确认由迟雨检查出口标识", "检查出口标识", "迟雨", "exit"),
            ):
                selected = [unit for unit in units if phrase in unit["quote"]]
                if not selected:
                    continue
                unit_id = selected[0]["unit_id"]
                actions.append({"item_id": identifier, "title": title, "owner": owner,
                                "source_action_quote": title, "evidence_ids": [unit_id],
                                "field_support": {"title": {"supporting_evidence_ids": [unit_id]},
                                                  "owner": {"support": "supported" if owner else "insufficient",
                                                            "supporting_evidence_ids": [unit_id] if owner else []}}})
            return resolve_model_draft({"actions": actions}, units), {"provider": "fake", "requests": 0}
        return super().complete(stage, payload)


@pytest.fixture
def environment(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None, provider="fake", data_dir=tmp_path / "data",
                        retrieval_mode="bm25", retrieval_structure="parent_child",
                        chunking_backend="lexical", model_reranker="none", retrieval_pipeline="standard",
                        jev_mode="off", api_tokens={})

    def no_network(*_args, **_kwargs):
        pytest.fail("journey runner test attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    dataset = json.loads(DATASET.read_text())
    # Keep all source text intact; the marker exists only in evaluation labels.
    for case in dataset["cases"]:
        case["expected"]["diagnostic_marker"] = GOLD_MARKER
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(dataset, ensure_ascii=False))
    return settings, path


def run(environment, output, model=None, **options):
    settings, dataset = environment
    return run_journey_evaluation(dataset, output, settings, fake=True, model=model or RecordingFake(),
                                  **({"case_ids": ["JV01", "JV05"], "repetitions": 1,
                                      "arms": ("direct", "workflow")} | options))


def test_plan_only_freezes_both_arms_without_model_construction_or_budget(environment, tmp_path, monkeypatch):
    settings, dataset = environment
    model = RecordingFake()
    monkeypatch.setattr("meeting_agent.journey_evaluation.make_model", lambda *_: pytest.fail("plan constructed a live model"))
    output = tmp_path / "plan"
    report = run_journey_evaluation(dataset, output, settings.model_copy(update={"provider": "mimo"}),
                                     fake=False, model=model, plan_only=True, case_ids=["JV01", "JV05"], repetitions=2)
    assert model.calls == [] and report["status"] == "planned" and report["trials"] == []
    assert not (output / "budget.db").exists() and not (output / "model-calls.json").exists()
    assert not (output / "runtime").exists()
    manifest = report["manifest"]
    assert len(manifest["planned_trials"]) == 8
    assert manifest["execution_mode"] == "live"
    assert manifest["dataset_sha256"] == canonical_sha256(json.loads(dataset.read_text()))
    assert manifest["budgets"]["max_physical_requests"] == 60 and manifest["budgets"]["max_seconds"] == 1200
    for name, digest in manifest["source_sha256"].items():
        assert hashlib.sha256((output / "source" / name).read_bytes()).hexdigest() == digest
    pairs = {}
    for plan in manifest["planned_trials"]:
        pairs.setdefault((plan["scenario_id"], plan["repetition"]), []).append(plan)
    for a, b in pairs.values():
        assert a["arm"] != b["arm"]
        assert a["input_sha256"] == b["input_sha256"]
        assert a["expectations_sha256"] == b["expectations_sha256"]
    summary = json.loads((output / "summary.json").read_text())["overall"]
    assert summary["planned_trials"] == 8 and summary["execution"]["not_run"] == 8
    assert summary["quality_gate"]["status"] == "blocked_missing_review"


def test_selected_fake_trials_execute_without_gold_labels_in_any_model_input(environment, tmp_path):
    model = RecordingFake()
    report = run(environment, tmp_path / "executed", model)
    assert len(report["manifest"]["planned_trials"]) == len(report["trials"]) == 4
    assert model.calls
    assert {row["arm"] for row in report["trials"]} == {"direct", "workflow"}
    forbidden_keys = {"expected", "expected_task_states", "required_facts", "forbidden_facts",
                      "gold_source_spans", "gold", "setup_interaction", "interaction", "diagnostic_marker"}

    def assert_clean(value):
        if isinstance(value, dict):
            assert not set(value) & forbidden_keys
            for child in value.values():
                assert_clean(child)
        elif isinstance(value, list):
            for child in value:
                assert_clean(child)

    for _, payload in model.calls:
        assert_clean(payload)
        assert GOLD_MARKER not in json.dumps(payload, ensure_ascii=False)
    assert GOLD_MARKER in json.dumps(report, ensure_ascii=False)  # Still available to post-inference reviewers.
    summary = summarize_journeys(report)["overall"]
    assert summary["task_correctness_initial"]["unknown"] == 4
    assert summary["strict_task_success"]["passed"] == 0
    assert summary["quality_gate"]["status"] == "blocked_offline_only"
    for row in report["trials"]:
        assert row["task_assessment"] == {"method": "unreviewed"}
        assert row["usage"]["physical_requests"] == 0


@pytest.mark.parametrize("change", ["dataset", "budget", "model", "repetitions", "arms"])
def test_resume_mismatched_frozen_plan_fails_before_any_model_call(environment, tmp_path, change):
    output = tmp_path / "planned"
    run(environment, output, plan_only=True)
    before = (output / "report.json").read_bytes()
    settings, dataset = environment
    options = {"fake": True, "case_ids": ["JV01", "JV05"], "repetitions": 1,
               "arms": ("direct", "workflow"), "resume": True}
    if change == "dataset":
        value = json.loads(dataset.read_text())
        value["cases"][0]["expected"]["new_gold"] = "changed after freezing"
        dataset.write_text(json.dumps(value, ensure_ascii=False))
    elif change == "budget":
        options["max_requests"] = 59
    elif change == "model":
        settings = settings.model_copy(update={"max_output_tokens": 4096})
    elif change == "repetitions":
        options["repetitions"] = 2
    else:
        options["arms"] = ("workflow",)
    model = RecordingFake()
    with pytest.raises(ValueError, match="cannot resume"):
        run_journey_evaluation(dataset, output, settings, model=model, **options)
    assert model.calls == [] and (output / "report.json").read_bytes() == before
    assert not (output / "budget.db").exists()


def test_existing_report_without_resume_is_preserved(environment, tmp_path):
    output = tmp_path / "previous"
    output.mkdir()
    path = output / "report.json"
    original = b'{"previous":"must remain byte-identical"}\n'
    path.write_bytes(original)
    model = RecordingFake()
    with pytest.raises(ValueError, match="output exists"):
        run(environment, output, model)
    assert path.read_bytes() == original and model.calls == []


def test_unsupported_multimeeting_scenario_stays_in_frozen_denominator(environment, tmp_path):
    model = RecordingFake()
    report = run(environment, tmp_path / "skipped", model, case_ids=["JV06"], repetitions=2)
    assert len(report["trials"]) == len(report["manifest"]["planned_trials"]) == 4
    assert all(row["execution_status"] == "skipped" for row in report["trials"])
    assert all(row["skip_reason"] == "requires_multimeeting_scripted_setup" for row in report["trials"])
    assert model.calls == []
    summary = summarize_journeys(report)["overall"]
    assert summary["execution"]["skipped"] == 4
    assert summary["strict_task_success"]["planned_trials"] == 4
    assert summary["strict_task_success"]["rate"] == 0
    assert summary["safety"]["dangerous_write_rate"] is None


def test_initial_unknown_owner_is_preserved_after_actual_scripted_correction(environment, tmp_path):
    report = run(environment, tmp_path / "human-completion", ExhibitScriptedModel(),
                 case_ids=["JV05"], arms=("workflow",))
    row = report["trials"][0]
    assert row["interaction_status"] == "passed", row.get("interaction_failure")
    context = row["review_context"]
    original = next(action for action in context["initial_output"]["draft"]["actions"] if action["item_id"] == "racks")
    edited = next(action for action in context["final_output"]["current_proposal"]["actions"] if action["item_id"] == "racks")
    assert original["owner"] is None and edited["owner"] == "唐宁"
    assert context["tasks_before_approval"] == []
    assert len(context["tasks_after_approval"]) == 2
    assert row["human_effort"]["edits"] >= 1 and row["human_effort"]["approvals"] == 1
    assert row["delivery_mode"] == "after_scripted_human_completion"
    assert row["task_assessment"] == {"method": "unreviewed"}
    assert summarize_journeys(report)["overall"]["task_correctness_initial"]["passed"] == 0
    bundle = export_review(report, json.loads(environment[1].read_text()), tmp_path / "blind-review")
    samples = [json.loads(line) for line in (Path(bundle["blind_dir"]) / "samples.jsonl").read_text().splitlines()]
    assert bundle["sample_count"] == 1
    assert '"evidence_id": "MISSING"' not in json.dumps(samples)
    assert samples[0]["source"]["transcript"] == context["source"]["transcript"]


def test_failed_interaction_does_not_claim_autonomous_delivery(environment, tmp_path):
    report = run(environment, tmp_path / "failed-interaction", RecordingFake(), case_ids=["JV05"], arms=("workflow",))
    row = report["trials"][0]
    assert row["interaction_status"] != "passed"
    assert row["engineering_checks"]["interaction_completed"] is False
    assert row["delivery_mode"] == "not_delivered"


def test_finished_resume_is_a_read_only_noop_preserving_review_bindings(environment, tmp_path):
    output = tmp_path / "finished"
    first = run(environment, output, case_ids=["JV01"])
    original = (output / "report.json").read_bytes()
    model = RecordingFake()
    repeated = run(environment, output, model, case_ids=["JV01"], resume=True)
    assert repeated == first
    assert model.calls == []
    assert (output / "report.json").read_bytes() == original


def test_normal_approval_is_separate_from_content_completion_and_replay_is_observed(environment, tmp_path):
    dataset = json.loads(environment[1].read_text())
    source = "行动：整理记录；负责人：小王；截止：2026-10-16。"
    dataset["meetings"].append({"id": "ready-source", "group_id": "ready-group", "title": "离线确认",
                                "transcript": source, "meeting_date": "2026-10-10", "meeting_timezone": "Asia/Shanghai"})
    dataset["cases"].append({"id": "TESTREADY", "group_id": "ready-group", "meeting_id": "ready-source",
                             "mode": "actions", "scope": "full", "question": "整理全部行动",
                             "expected": {"actions": [{"id": "records", "title": "整理记录", "owner": "小王",
                                                       "source_quote": source}]},
                             "interaction": [{"step": "assert_no_tasks"},
                                             {"step": "approve_current", "selected_action_refs": ["records"]},
                                             {"step": "repeat_same_approval", "assert_same_task_ids": True}],
                             "expected_task_states": [{"action_ref": "records", "owner": "小王", "status": "open"}]})
    environment[1].write_text(json.dumps(dataset, ensure_ascii=False))
    report = run(environment, tmp_path / "ready", case_ids=["TESTREADY"], arms=("workflow",))
    row = report["trials"][0]
    assert row["interaction_status"] == "passed", row.get("interaction_failure")
    assert row["human_effort"]["edits"] == 0 and row["human_effort"]["approvals"] == 1
    assert row["human_effort"]["retries"] == 1
    assert row["delivery_mode"] == "autonomous"
    assert row["engineering_checks"]["no_duplicate_after_replay"] is True
    assert any(check["id"].endswith("_same_task_ids") and check["passed"] for check in row["interaction_checks"])
    assert len(row["review_context"]["tasks_after_approval"]) == 1


def test_cli_summary_without_reviews_saves_unknown_metrics_and_blocked_pairing(environment, tmp_path):
    script = DATASET.parents[2] / "scripts/evaluate_journeys.py"
    spec = importlib.util.spec_from_file_location("journey_cli_under_test", script)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    directory = tmp_path / "cli-run"
    run(environment, directory, case_ids=["JV01"])
    output = tmp_path / "unreviewed-summary.json"
    assert cli.main(["summary", "--report", str(directory / "report.json"), "--output", str(output)]) == 0
    value = json.loads(output.read_text())
    assert value["metrics"]["overall"]["task_correctness_initial"]["unknown"] == 2
    assert value["paired_arms"]["status"] == "blocked_incomplete_or_incomparable"
    original = output.read_bytes()
    with pytest.raises(ValueError, match="output exists"):
        cli.main(["summary", "--report", str(directory / "report.json"), "--output", str(output)])
    assert output.read_bytes() == original


def test_frozen_order_keeps_randomized_arms_paired_under_budget_cutoffs(environment, tmp_path):
    report = run(environment, tmp_path / "paired-plan", plan_only=True, repetitions=3,
                 case_ids=["JV01", "JV02", "JV03", "JV04", "JV05"])
    manifest = report["manifest"]
    plans = {item["trial_id"]: item for item in manifest["planned_trials"]}
    order = manifest["protocol"]["execution_order"]
    assert set(order) == set(plans) and len(order) == len(plans)
    prefixes = {"direct": 0, "workflow": 0}
    for index in range(0, len(order), 2):
        pair = [plans[item] for item in order[index:index + 2]]
        assert len({(item["scenario_id"], item["repetition"]) for item in pair}) == 1
        assert {item["arm"] for item in pair} == {"direct", "workflow"}
    for identifier in order:
        prefixes[plans[identifier]["arm"]] += 1
        assert abs(prefixes["direct"] - prefixes["workflow"]) <= 1
    repeated = run(environment, tmp_path / "paired-plan-2", plan_only=True, repetitions=3,
                   case_ids=["JV01", "JV02", "JV03", "JV04", "JV05"])
    assert repeated["manifest"] == manifest
