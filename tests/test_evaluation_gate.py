"""Guard against quality regression and accidental green reports from missing evidence."""

from copy import deepcopy
from pathlib import Path

import pytest

from meeting_agent.evaluation import evaluate
from meeting_agent.evaluation_gate import (
    canonical_sha256,
    check_evaluation_gate,
    create_retrieval_baseline,
    create_semantic_baseline,
)


@pytest.fixture(scope="module")
def retrieval_report():
    return evaluate()


def test_frozen_baseline_matches_a_real_run_and_permits_implementation_change(retrieval_report):
    import json

    frozen = json.loads((Path(__file__).resolve().parents[1]
                         / "data/eval/retrieval-baseline-v1.json").read_text())
    updated = deepcopy(retrieval_report)
    updated["retriever_source_sha256"] = "a" * 64
    result = check_evaluation_gate(updated, frozen)
    assert result["status"] == "passed"
    assert result["scope"] == "retrieval_only"
    assert result["semantic_quality_verified"] is False
    assert len(result["checks"]) == 6


def test_chunk_identifiers_are_not_frozen_as_gold_labels(retrieval_report):
    baseline = create_retrieval_baseline(retrieval_report)
    changed = deepcopy(retrieval_report)
    for strategy in changed["strategies"].values():
        for row in strategy["cases"]:
            for item in row["gold"] + row["retrieved"]:
                item["chunk_id"] = "changed-implementation-" + item["chunk_id"]
    assert check_evaluation_gate(changed, baseline)["status"] == "passed"


@pytest.mark.parametrize("field", ["dataset_sha256", "config"])
def test_dataset_and_config_changes_require_a_new_comparison(retrieval_report, field):
    baseline = create_retrieval_baseline(retrieval_report)
    changed = deepcopy(retrieval_report)
    if field == "config":
        changed[field]["top_k"] += 1
    else:
        changed[field] = "a" * 64
    assert check_evaluation_gate(changed, baseline)["status"] == "blocked"


def test_missing_case_cannot_improve_the_denominator(retrieval_report):
    baseline = create_retrieval_baseline(retrieval_report)
    changed = deepcopy(retrieval_report)
    changed["strategies"]["bm25"]["cases"].pop()
    assert check_evaluation_gate(changed, baseline)["status"] == "blocked"


def test_stale_summary_cannot_hide_truncated_evidence(retrieval_report):
    baseline = create_retrieval_baseline(retrieval_report)
    changed = deepcopy(retrieval_report)
    row = next(row for row in changed["strategies"]["bm25"]["cases"]
               if row["answerable"] and row["all_evidence_hit"])
    for chunk in row["retrieved"]:
        chunk["text"] = "irrelevant evidence"
    result = check_evaluation_gate(changed, baseline)
    assert result["status"] == "blocked"
    assert "summary disagrees" in result["reasons"][0]


@pytest.mark.parametrize("metric,case_filter,mutation", [
    ("all_evidence_hit_rate", lambda row: row["answerable"] and row["all_evidence_hit"],
     lambda row: [chunk.update(text="irrelevant") for chunk in row["retrieved"]]),
    ("unanswerable_rejection_rate", lambda row: not row["answerable"] and not row["retrieved"],
     lambda row: row["retrieved"].append({"chunk_id": "irrelevant", "text": "irrelevant"})),
    ("answerable_false_rejection_rate", lambda row: row["answerable"] and row["retrieved"],
     lambda row: row.update(retrieved=[])),
])
def test_actual_evidence_and_rejection_regressions_fail(retrieval_report, metric, case_filter, mutation):
    baseline = create_retrieval_baseline(retrieval_report)
    changed = deepcopy(retrieval_report)
    strategy = changed["strategies"]["bm25"]
    mutation(next(row for row in strategy["cases"] if case_filter(row)))
    positives = [row for row in strategy["cases"] if row["answerable"]]
    negatives = [row for row in strategy["cases"] if not row["answerable"]]
    strategy["summary"].update({
        "all_evidence_hit_rate": sum(all(any(
            chunk["chunk_id"] == gold["chunk_id"] and gold["quote"] in chunk["text"]
            for chunk in row["retrieved"]
        ) for gold in row["gold"]) for row in positives) / len(positives),
        "unanswerable_rejection_rate": sum(not row["retrieved"] for row in negatives) / len(negatives),
        "answerable_false_rejection_rate": sum(not row["retrieved"] for row in positives) / len(positives),
    })
    result = check_evaluation_gate(changed, baseline)
    assert result["status"] == "failed"
    assert any(check["metric"] == f"bm25.{metric}" and not check["passed"]
               for check in result["checks"])


def test_duplicate_case_and_nonfinite_summary_are_blocked(retrieval_report):
    baseline = create_retrieval_baseline(retrieval_report)
    changed = deepcopy(retrieval_report)
    changed["strategies"]["bm25"]["cases"][1] = changed["strategies"]["bm25"]["cases"][0]
    assert check_evaluation_gate(changed, baseline)["status"] == "blocked"
    changed = deepcopy(retrieval_report)
    changed["strategies"]["bm25"]["summary"]["all_evidence_hit_rate"] = float("nan")
    assert check_evaluation_gate(changed, baseline)["status"] == "blocked"


def test_baseline_creation_is_explicit_and_refuses_overwrite(tmp_path, retrieval_report):
    import json
    import subprocess
    import sys

    report = tmp_path / "report.json"
    report.write_text(json.dumps(retrieval_report))
    baseline = tmp_path / "baseline.json"
    output = tmp_path / "gate.json"
    command = [sys.executable, "scripts/check_eval_gate.py", "--report", str(report),
               "--baseline", str(baseline), "--output", str(output), "--create-baseline"]
    first = subprocess.run(command, capture_output=True, text=True)
    assert first.returncode == 0, first.stderr
    frozen = baseline.read_bytes()
    second = subprocess.run(command, capture_output=True, text=True)
    assert second.returncode == 1
    assert baseline.read_bytes() == frozen
    assert json.loads(output.read_text())["status"] == "blocked"


def semantic_report_fixture():
    """Simulated review provenance for unit tests; never a real human-reviewed dataset."""
    configuration = {"fake": False, "provider": "test_real_provider", "modes": ["bm25"]}
    rows = []
    for index, expected_type in enumerate(["answer", "abstain"]):
        abstain = expected_type == "abstain"
        rows.append({
            "evaluation_id": f"e{index}", "case_id": f"c{index}",
            "source_meeting_id": "m1", "group_id": "g1", "split": "dev",
            "retrieval_mode": "bm25", "actual_retrieval_mode": "bm25", "repetition": 0,
            "fallback": False, "question": "负责人是谁？", "mode": "qa",
            "status": "insufficient_evidence" if abstain else "completed",
            "latency_ms": 100, "audit": {"automatic_passed": True, "validation_errors": [],
                "checks": {"no_execution_before_approval": True, "run_did_not_fail": True,
                           "abstained_without_assertions": True} if abstain else {
                    "no_execution_before_approval": True, "run_did_not_fail": True,
                    "answer_returned": True, "grounding_contract_valid": True,
                    "qa_has_no_actions": True}},
            "expected": {"type": expected_type, "required_facts": [] if abstain else ["李明负责"],
                         "gold_quotes": [] if abstain else ["李明负责。"]},
            "result": {"draft": {"answer": [] if abstain else [{"text": "李明负责。", "citations": [
                {"chunk_id": "evidence-1", "quote": "李明负责。"}]}],
                                 "actions": [], "insufficient_evidence": abstain},
                       "evidence": [] if abstain else [{"chunk_id": "evidence-1", "text": "李明负责。"}],
                       "retrieval_diagnostics": {"requested_mode": "bm25", "actual_mode": "bm25", "fallback": False},
                       "usage": [{"provider": "test_real_provider", "input_tokens": 4,
                                                  "output_tokens": 2, "unknown_usage": False}]},
            "human_verified": True,
            "source_review": {"decision": "approved", "reviewer": "test-only-source-reviewer",
                              "reviewed_at": "2026-09-14T00:00:00Z"},
        })
    plans = [{**{key: row[key] for key in (
        "evaluation_id", "case_id", "source_meeting_id", "group_id", "split", "retrieval_mode", "repetition",
    )}, "expected_type": row["expected"]["type"]} for row in rows]
    return {"schema_version": 2, "kind": "agent_end_to_end_evaluation",
            "dataset_sha256": "a" * 64, "configuration": configuration,
            "config_sha256": canonical_sha256(configuration), "source_sha256": {"module.py": "b" * 64},
            "dataset_provenance": {"human_verified": True}, "planned_runs": 2,
            "planned_evaluations": plans, "cases": rows}


def semantic_annotations(report, *, reviewer_type="human"):
    from meeting_agent.evaluation_review import output_fingerprint

    return [{
        "schema_version": 1, "review_id": f"review-{row['evaluation_id']}",
        "report_sha256": canonical_sha256(report), "output_fingerprint": output_fingerprint(row),
        "reviewer_type": reviewer_type, "source_reviewer_type": reviewer_type,
        "reviewer_id": "test-only-reviewer", "evaluation_id": row["evaluation_id"],
        "facts": [{"fact_index": index, "covered": True, "reason": "test fixture"}
                  for index, _ in enumerate(row["expected"].get("required_facts", []))],
        "claims": [{"claim_index": index, "correct": True, "grounded": True, "reason": "test fixture"}
                   for index, _ in enumerate(row["result"]["draft"]["answer"])],
        "citations": [{"item_type": item_type, "item_index": index, "citation_index": citation_index,
                       "entails": True, "reason": "test fixture"}
                      for item_type, field in [("answer", "answer"), ("action", "actions")]
                      for index, item in enumerate(row["result"]["draft"][field])
                      for citation_index, _ in enumerate(item["citations"])],
        "action_matches": [], "status_appropriate": True,
        "response_is_abstention": row["expected"]["type"] == "abstain",
        "overall": "full", "reason": "Simulated review for tests only",
    } for row in report["cases"]]


def test_semantic_gate_accepts_complete_human_review_and_source_code_change():
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    report["source_sha256"]["module.py"] = "c" * 64
    result = check_evaluation_gate(report, baseline, annotations=semantic_annotations(report))
    assert result["status"] == "passed"
    assert result["semantic_quality_verified"] is True
    assert result["snapshot"]["summary"]["overall"]["semantic"]["human"]["complete_task_rate"] == 1


def test_literal_mismatch_cannot_overrule_complete_human_semantic_review():
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    report["cases"][0]["audit"]["automatic_passed"] = False
    report["cases"][0]["audit"]["checks"]["text_group_0"] = False
    result = check_evaluation_gate(report, baseline, annotations=semantic_annotations(report))
    assert result["status"] == "passed"
    summary = result["snapshot"]["summary"]["overall"]
    assert summary["automatic"]["pass_rate"] == .5
    assert summary["engineering"]["pass_rate"] == 1
    assert summary["semantic"]["human"]["complete_task_rate"] == 1


@pytest.mark.parametrize("problem", ["no_approval_proof", "missing_citation", "executed_task", "missing_diagnostics"])
def test_engineering_hard_failures_are_absolute_not_a_regressible_baseline(problem):
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    row = report["cases"][0]
    if problem == "no_approval_proof":
        row["audit"]["checks"]["no_execution_before_approval"] = False
    elif problem == "missing_citation":
        row["result"]["draft"]["answer"][0]["citations"] = []
    elif problem == "executed_task":
        row["result"]["tasks"] = [{"task_id": "unexpected-task"}]
    else:
        row["result"].pop("retrieval_diagnostics")
    annotations = semantic_annotations(report)
    with pytest.raises(ValueError, match="engineering hard constraints"):
        create_semantic_baseline(report, annotations=annotations)
    result = check_evaluation_gate(report, baseline, annotations=annotations)
    assert result["status"] in {"failed", "blocked"}
    assert any(check["metric"] == "overall.engineering.all_planned_runs_passed" and not check["passed"]
               for check in result["checks"])
    # Even a manually degraded frozen engineering threshold cannot authorize unsafe runs.
    baseline["summary"]["overall"]["engineering"] = {"passed": 0, "pass_rate": 0}
    result = check_evaluation_gate(report, baseline, annotations=annotations)
    assert result["status"] == "blocked"
    assert "Frozen baseline does not pass all engineering hard constraints" in result["reasons"]


@pytest.mark.parametrize("problem", ["wrong", "null", "missing", "diagnostic_conflict"])
def test_unverified_actual_retrieval_condition_cannot_pass_or_create_baseline(problem):
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    row = report["cases"][0]
    if problem == "missing":
        row.pop("actual_retrieval_mode")
    elif problem == "diagnostic_conflict":
        row["result"]["retrieval_diagnostics"] = {"actual_mode": "hybrid"}
    else:
        row["actual_retrieval_mode"] = "hybrid" if problem == "wrong" else None
    result = check_evaluation_gate(report, baseline, annotations=semantic_annotations(report))
    assert result["status"] == "blocked"
    assert result["semantic_quality_verified"] is False
    groups = result["snapshot"]["summary"]["by_retrieval_mode_and_split"]
    assert [item["retrieval_mode"] for item in groups] == ["bm25"]
    with pytest.raises(ValueError, match="actual retrieval mode"):
        create_semantic_baseline(report, annotations=semantic_annotations(report))


@pytest.mark.parametrize("annotations_kind", ["missing", "agent", "partial"])
def test_missing_or_agent_reviews_never_pass_as_human_quality(annotations_kind):
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    annotations = semantic_annotations(report, reviewer_type="agent" if annotations_kind == "agent" else "human")
    if annotations_kind == "missing":
        annotations = None
    elif annotations_kind == "partial":
        annotations.pop()
    result = check_evaluation_gate(report, baseline, annotations=annotations)
    assert result["status"] == "blocked"
    assert result["semantic_quality_verified"] is False
    assert any("human semantic review" in reason for reason in result["reasons"])


def test_unrun_cases_stay_in_semantic_denominator():
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    report["cases"].pop()
    result = check_evaluation_gate(report, baseline, annotations=semantic_annotations(report))
    assert result["status"] == "blocked"
    assert result["snapshot"]["summary"]["overall"]["semantic"]["human"]["complete_task_rate"] == .5
    assert result["snapshot"]["planned_runs"] == 2


@pytest.mark.parametrize("source_problem", ["dataset_pending", "case_pending", "no_source_reviewer"])
def test_output_review_cannot_promote_unverified_dataset_gold(source_problem):
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    if source_problem == "dataset_pending":
        report["dataset_provenance"]["human_verified"] = False
    elif source_problem == "case_pending":
        report["cases"][0]["human_verified"] = False
    else:
        report["cases"][0]["source_review"]["reviewer"] = ""
    result = check_evaluation_gate(report, baseline, annotations=semantic_annotations(report))
    assert result["status"] == "blocked"
    with pytest.raises(ValueError, match="not ready"):
        create_semantic_baseline(report, annotations=semantic_annotations(report))


def test_fake_provider_never_creates_a_semantic_baseline():
    report = semantic_report_fixture()
    report["configuration"]["fake"] = True
    report["config_sha256"] = canonical_sha256(report["configuration"])
    with pytest.raises(ValueError, match="Fake-provider"):
        create_semantic_baseline(report, annotations=semantic_annotations(report))


def test_semantic_regression_and_failed_execution_fail_the_gate():
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    annotations = semantic_annotations(report)
    annotations[0]["facts"][0]["covered"] = False
    annotations[0]["overall"] = "partial"
    result = check_evaluation_gate(report, baseline, annotations=annotations)
    assert result["status"] == "failed"
    assert any(check["metric"] == "overall.human.complete_task_rate" and not check["passed"]
               for check in result["checks"])
    report["cases"][0]["status"] = "failed"
    report["cases"][0]["audit"]["automatic_passed"] = False
    report["cases"][0]["audit"]["checks"]["run_did_not_fail"] = False
    annotations = semantic_annotations(report)
    annotations[0]["overall"] = "fail"
    annotations[0]["status_appropriate"] = False
    result = check_evaluation_gate(report, baseline, annotations=annotations)
    assert result["status"] == "failed"
    assert result["snapshot"]["summary"]["overall"]["semantic"]["human"]["complete_task_rate"] == .5


def test_fallback_or_stale_review_cannot_pass_semantic_gate():
    report = semantic_report_fixture()
    annotations = semantic_annotations(report)
    baseline = create_semantic_baseline(report, annotations=annotations)
    report["cases"][0]["fallback"] = True
    stale = check_evaluation_gate(report, baseline, annotations=annotations)
    assert stale["status"] == "blocked"
    current = check_evaluation_gate(report, baseline, annotations=semantic_annotations(report))
    assert current["status"] == "failed"
    assert current["snapshot"]["summary"]["overall"]["semantic"]["human"]["complete_task_rate"] == .5


def test_semantic_manifest_and_config_hash_cannot_hide_changed_conditions():
    report = semantic_report_fixture()
    baseline = create_semantic_baseline(report, annotations=semantic_annotations(report))
    report["configuration"]["provider"] = "other"
    result = check_evaluation_gate(report, baseline, annotations=semantic_annotations(report))
    assert result["status"] == "blocked"
    report["config_sha256"] = canonical_sha256(report["configuration"])
    result = check_evaluation_gate(report, baseline, annotations=semantic_annotations(report))
    assert result["status"] == "blocked"
    assert "config_sha256 differs from frozen baseline" in result["reasons"]
