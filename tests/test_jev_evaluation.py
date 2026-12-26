"""Evaluate experiment integrity; fixture results are not model-quality evidence."""

import copy
import json
from pathlib import Path

import pytest

import meeting_agent.jev_evaluation as evaluation
from meeting_agent.config import Settings
from meeting_agent.provider import ModelError

DATASET = Path(__file__).parents[1] / "data/eval/jev-review-v1.json"
SECRET = "secret-never-written-to-evaluation"
LABEL = "reference-label-not-for-inference"


def configuration(tmp_path, **updates):
    return Settings(_env_file=None, provider="fake", api_key=SECRET, jev_api_key=SECRET,
                    data_dir=tmp_path / "runtime", **updates)


def dataset(tmp_path, count=2):
    data = json.loads(DATASET.read_text())
    data["cases"] = data["cases"][:count]
    for case in data["cases"]:
        case["label_rationale"] = LABEL
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(data, ensure_ascii=False))
    return path


class ObservedModel:
    def __init__(self, arm, calls, fail=False):
        self.arm, self.calls, self.fail = arm, calls, fail

    def complete(self, stage, payload):
        self.calls.append((self.arm, stage, copy.deepcopy(payload)))
        usage = {"requests": 1, "input_tokens": 100, "output_tokens": 5,
                 "unknown_usage": False, "cost_usd": None, "api_key": SECRET}
        if self.fail:
            raise ModelError("PROVIDER_TRANSIENT_ERROR", {**usage, "input_tokens": None,
                "unknown_usage": True, "known_input_tokens": 100, "known_cost_usd": .003})
        return {"assessment": "complete", "missing_aspects": [], "issues": [],
                "rationale": "测试响应"}, usage


def evaluate(tmp_path, **kwargs):
    path = tmp_path / "dataset.json"
    if not path.exists():
        path = dataset(tmp_path)
    return evaluation.run_jev_evaluation(path, tmp_path / "report.json", configuration(tmp_path),
                                        repetitions=2, progress=None, **kwargs)


def test_synthetic_dataset_validates_and_every_case_reaches_gate():
    data, fingerprint = evaluation.load_review_dataset(DATASET)
    from meeting_agent.jev_review import review_questions

    assert len(data["cases"]) == 24 and len(fingerprint) == 64
    assert not data["human_verified"]
    for case in data["cases"]:
        result = review_questions(case["payload"])
        assert result is not None, case["case_id"]


def test_identical_payloads_labels_excluded_and_counterbalanced_orders(tmp_path):
    calls = []
    report = evaluate(tmp_path, model_factory=lambda cfg: ObservedModel(cfg.jev_mode, calls))
    assert report["complete"] and len(calls) == 8
    assert LABEL not in json.dumps(calls) and SECRET not in (tmp_path / "report.json").read_text()
    for case_id in {row["case_id"] for row in report["rows"]}:
        trials = [row for row in report["rows"] if row["case_id"] == case_id]
        assert len({row["payload_sha256"] for row in trials}) == 1
        assert {row["position_in_block"] for row in trials if row["arm"] == "off"} == {0, 1}
    off = report["summary"]["arms"]["off"]
    assert off["review_labels"]["false_accepts"] == 2
    assert off["review_labels"]["false_rejects"] == 0
    assert off["actual_cost_usd"] is None
    assert report["summary"]["adoption_conclusion"] == "insufficient_evidence"


def test_fixture_suppresses_quality_latency_and_cost_comparisons(tmp_path):
    report = evaluate(tmp_path, fixture=True)
    assert report["summary"]["semantic_review_status"] == "fixture_only"
    for arm in report["summary"]["arms"].values():
        assert arm["latency_ms_all_attempts"] is None
        assert arm["review_labels"] is None
        assert arm["actual_cost_usd"] is None
        assert arm["correct_or_contract_passed_planned_rate"] is None
    assert report["summary"]["paired"]["cascade_minus_off"]["correctness_delta"] is None


def test_unknown_attempts_keep_known_subtotals_without_claiming_total_cost():
    raw = {"jev_mode": "cascade", "jev_outcome": "error", "jev_fallback": True,
           "input_tokens": None, "output_tokens": None, "cost_usd": None,
           "requests": 3, "unknown_usage": True,
           "decision_usage": {"requests": 2, "input_tokens": None, "output_tokens": None,
               "unknown_usage": True, "known_input_tokens": 70, "known_output_tokens": 2,
               "known_cost_usd": .001, "cost_usd": None},
           "generation_usage": {"requests": 1, "input_tokens": 100, "output_tokens": 5,
               "unknown_usage": False, "cost_usd": .02}}
    usage = evaluation._sum_usage([raw])
    assert usage["input_tokens"] is None and usage["cost_usd"] is None
    assert usage["known_input_tokens"] == 170
    assert usage["known_output_tokens"] == 7
    assert usage["known_cost_usd"] == pytest.approx(.021)
    assert usage["requests"] == 3
    evaluation._estimate_cost(usage, {"input_usd_per_million": 2, "output_usd_per_million": 3})
    assert usage["estimated_cost_usd"] is None


def test_estimates_are_separate_and_unknown_tokens_prevent_underpricing(tmp_path):
    calls = []
    report = evaluate(tmp_path, model_factory=lambda cfg: ObservedModel(cfg.jev_mode, calls),
                      generation_input_usd_per_million=2, generation_output_usd_per_million=4)
    for arm in report["summary"]["arms"].values():
        assert arm["actual_cost_usd"] is None
        assert arm["estimated_cost_usd"] == pytest.approx(4 * .00022)
    usage = evaluation._sum_usage([{"input_tokens": None, "output_tokens": 5,
                                   "requests": 2, "unknown_usage": True}])
    evaluation._estimate_cost(usage, {"input_usd_per_million": 2, "output_usd_per_million": 4})
    assert usage["estimated_cost_usd"] is None


def test_failures_remain_in_denominator_and_resume_does_not_repeat_them(tmp_path):
    calls = []

    def factory(cfg):
        return ObservedModel(cfg.jev_mode, calls, fail=cfg.jev_mode == "cascade")

    report = evaluate(tmp_path, model_factory=factory)
    arm = report["summary"]["arms"]["cascade"]
    assert arm["errors"] == arm["planned"] == 4
    assert arm["correct_or_contract_passed_planned_rate"] == 0
    assert arm["known_input_tokens"] == 400
    assert arm["actual_cost_usd"] is None
    assert arm["known_cost_subtotal_usd"] == pytest.approx(.012)
    before = len(calls)
    evaluate(tmp_path, model_factory=factory, resume=True)
    assert len(calls) == before


def test_plan_only_no_model_calls_and_resume_preserves_plan(tmp_path):
    calls = []

    def factory(cfg):
        return ObservedModel(cfg.jev_mode, calls)

    plan = evaluate(tmp_path, model_factory=factory, plan_only=True)
    assert not calls and not plan["rows"]
    report = evaluate(tmp_path, model_factory=factory, resume=True)
    assert report["planned_trials"] == plan["planned_trials"] and report["complete"]
    with pytest.raises(ValueError, match="overwrite"):
        evaluate(tmp_path, model_factory=factory)
    with pytest.raises(ValueError, match="identical"):
        evaluate(tmp_path, model_factory=factory, resume=True, order_seed=99)


def test_resume_records_interrupted_call_without_retrying_it(tmp_path):
    report = evaluate(tmp_path, fixture=True, plan_only=True)
    pending = report["planned_trials"][0]
    report["in_progress"] = pending["trial_id"]
    (tmp_path / "report.json").write_text(json.dumps(report))
    calls = []
    resumed = evaluate(tmp_path, fixture=True, resume=True,
                       model_factory=lambda cfg: ObservedModel(cfg.jev_mode, calls))
    assert len(calls) == 7
    row = next(row for row in resumed["rows"] if row["trial_id"] == pending["trial_id"])
    assert row["status"] == "interrupted" and row["usage"]["unknown_usage"]
    assert row["latency_ms"] is None and row["usage"]["cost_usd"] is None


def test_resume_rejects_tampered_data_or_records(tmp_path):
    report = evaluate(tmp_path, fixture=True)
    report["rows"][0]["correct"] = not report["rows"][0]["correct"]
    (tmp_path / "report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="checksum"):
        evaluate(tmp_path, fixture=True, resume=True)


def test_live_preflight_requires_generation_provider_and_dedicated_key(tmp_path):
    path = dataset(tmp_path)
    with pytest.raises(ValueError, match="real generation"):
        evaluation.run_jev_evaluation(path, tmp_path / "fake.json", configuration(tmp_path))
    cfg = Settings(_env_file=None, provider="deepseek", api_key=SECRET, jev_api_key="")
    with pytest.raises(ValueError, match="JEV_OPENROUTER_API_KEY"):
        evaluation.run_jev_evaluation(path, tmp_path / "real.json", cfg)
    assert not (tmp_path / "real.json").exists()


def test_paired_bootstrap_uses_case_clusters_not_repetitions():
    pairs = []
    for case, delta in [("a", 2), ("b", 4)]:
        for _ in range(4):
            pairs.append(({"case_id": case, "x": 1}, {"case_id": case, "x": 1 + delta}))
    def metric(row):
        return row["x"]

    first = evaluation._paired_interval(pairs, metric)
    assert first == evaluation._paired_interval(pairs, metric)
    assert first["case_clusters"] == 2 and first["mean_delta"] == 3
    assert first["ci95"] == [2, 4]


def test_end_to_end_fixture_is_network_free_and_never_approves(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Offline fixture attempted network retrieval")

    monkeypatch.setattr(evaluation, "RetrievalService", forbidden)
    data = {"dataset_id": "synthetic-e2e", "human_verified": False,
            "meetings": [{"meeting_id": "m", "group_id": "series", "title": "会议",
                          "visibility": "synthetic", "transcript": "行动：提交验收报告；负责人：王芳；截止：下周五。"}],
            "cases": [{"case_id": "a", "meeting_id": "m", "mode": "actions",
                       "question": "列出已确认的行动项。", "expected": {"type": "actions"}}]}
    path = tmp_path / "e2e.json"
    path.write_text(json.dumps(data, ensure_ascii=False))
    report = evaluation.run_jev_evaluation(path, tmp_path / "report.json",
        configuration(tmp_path, retrieval_mode="hybrid"), fixture=True, suite="end-to-end",
        repetitions=1, progress=None)
    assert report["complete"] and len(report["rows"]) == 2
    for row in report["rows"]:
        assert row["workflow_status"] == "awaiting_approval"
        assert row["audit"]["checks"]["no_execution_before_approval"]
        assert row["cluster_id"] == "series"
    assert report["configuration"]["fixture_retrieval"] == "network-free legacy lexical"
