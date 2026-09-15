import copy
import json

import pytest

from meeting_agent.evaluation_review import (
    canonical_sha256,
    export_review,
    hard_constraint_checks,
    import_annotations,
    output_fingerprint,
    paired_meeting_bootstrap,
    summarize_report,
)


def report_fixture(planned=1):
    row = {"evaluation_id": "secret-run-v2", "case_id": "secret-case", "source_meeting_id": "source-secret",
           "group_id": "related-group-secret", "split": "development", "retrieval_mode": "hybrid",
           "repetition": 0, "actual_retrieval_mode": "hybrid", "fallback": False,
           "question": "最终负责人是谁？", "mode": "qa", "status": "completed", "latency_ms": 100,
           "expected": {"type": "answer", "required_facts": ["李明最终负责"], "gold_quotes": ["最终由李明负责。"]},
           "result": {"draft": {"answer": [{"text": "最终由李明负责。",
                        "citations": [{"chunk_id": "hybrid-model-secret-chunk", "quote": "最终由李明负责。"}]}],
                        "actions": [], "uncertainties": [], "insufficient_evidence": False},
                      "evidence": [{"chunk_id": "hybrid-model-secret-chunk", "meeting_id": "source-secret",
                                    "text": "最终由李明负责。", "score": .999}],
                      "retrieval_diagnostics": {"secret": "qdrant-rerank-model", "requested_mode": "hybrid",
                                                "actual_mode": "hybrid", "fallback": False},
                      "usage": [{"provider": "deepseek", "input_tokens": 100, "output_tokens": 20,
                                 "unknown_usage": False}]},
           "audit": {"automatic_passed": True, "validation_errors": [], "checks": {
               "no_execution_before_approval": True, "run_did_not_fail": True,
               "answer_returned": True, "grounding_contract_valid": True, "qa_has_no_actions": True,
           }}, "events": [{"model": "leaked-version"}]}
    plans = [{key: row[key] for key in ["evaluation_id", "case_id", "source_meeting_id", "group_id",
                                      "split", "retrieval_mode", "repetition"]} | {"expected_type": "answer"}]
    for i in range(1, planned):
        plans.append({**plans[0], "evaluation_id": f"unrun-{i}", "case_id": f"unrun-case-{i}"})
    return {"schema_version": 2, "kind": "agent_end_to_end_evaluation", "dataset_sha256": "data-secret",
            "config_sha256": "config-secret", "source_sha256": "source-code-secret", "planned_runs": planned,
            "planned_evaluations": plans, "cases": [row]}


def fill_template(template, reviewer_type="human", reviewer_id="reviewer-1"):
    annotation = copy.deepcopy(template)
    annotation.update(reviewer_type=reviewer_type, reviewer_id=reviewer_id, overall="full",
                      reason="逐条核验了原文及引用。", status_appropriate=True, response_is_abstention=False)
    for fact in annotation["facts"]:
        fact.update(covered=True, reason="原文支持")
    for claim in annotation["claims"]:
        claim.update(correct=True, grounded=True, reason="原文支持")
    for citation in annotation["citations"]:
        citation.update(entails=True, reason="引用支持对应结论")
    return annotation


def packet_fixture(tmp_path, report=None, name="packet"):
    report = report or report_fixture()
    packet = export_review(report, tmp_path / name)
    templates = [json.loads(line) for line in open(packet["annotations_template"])]
    return report, packet, templates


def normalized(tmp_path, report=None, reviewer_type="human", name="packet"):
    report, packet, templates = packet_fixture(tmp_path, report, name)
    annotations = [fill_template(t, reviewer_type) for t in templates]
    return report, import_annotations(report, annotations, packet["key"],
                                     reviewer_type=reviewer_type, reviewer_id="reviewer-1")


def test_blind_export_whitelists_content_and_keeps_secret_key_separate(tmp_path):
    report, packet, templates = packet_fixture(tmp_path)
    blind = tmp_path / "packet" / "blind"
    files = [p.read_text() for p in blind.iterdir()]
    combined = "\n".join(files)
    for value in ["secret-run", "secret-case", "source-secret", "related-group-secret", "hybrid",
                  "qdrant", "leaked-version", "config-secret", "source-code-secret", "data-secret",
                  "automatic_passed", "retrieval_mode", "development", "0.999"]:
        assert value not in combined
    assert "最终由李明负责" in combined
    sample = json.loads((blind / "samples.jsonl").read_text())
    assert sample["output"]["answer"][0]["citations"][0]["evidence_id"] == "E1"
    assert (tmp_path / "packet" / "private" / "source-report.json").exists()
    assert templates[0]["report_sha256"] == canonical_sha256(report)
    assert templates[0]["review_id"] != report["cases"][0]["evaluation_id"]
    packet2 = export_review(report, tmp_path / "second-packet")
    assert packet2["report_sha256"] == packet["report_sha256"]
    assert json.loads(open(packet2["annotations_template"]).read())["review_id"] != templates[0]["review_id"]
    with pytest.raises(ValueError, match="overwrite"):
        export_review(report, tmp_path / "packet")


def test_template_cannot_be_imported_as_completed_review(tmp_path):
    report, packet, templates = packet_fixture(tmp_path)
    with pytest.raises(ValueError):
        import_annotations(report, templates, packet["key"], reviewer_type="human", reviewer_id="reviewer-1")


def test_agent_cannot_claim_human_from_agent_import_source(tmp_path):
    report, packet, templates = packet_fixture(tmp_path)
    human_label = fill_template(templates[0], "human")
    with pytest.raises(ValueError, match="provenance mismatch"):
        import_annotations(report, [human_label], packet["key"], reviewer_type="agent", reviewer_id="reviewer-1")
    agent = fill_template(templates[0], "agent")
    reviews = import_annotations(report, [agent], packet["key"], reviewer_type="agent", reviewer_id="reviewer-1")
    summary = summarize_report(report, reviews)["overall"]["semantic"]
    assert summary["human"]["complete_task_rate"] == 0
    assert summary["human"]["missing_review_runs"] == 1
    assert summary["agent"]["complete_task_rate"] == 1
    reviews[0]["reviewer_type"] = "human"
    with pytest.raises(ValueError, match="provenance"):
        summarize_report(report, reviews)


def test_report_and_output_fingerprints_reject_stale_or_foreign_associations(tmp_path):
    report, packet, templates = packet_fixture(tmp_path)
    annotation = fill_template(templates[0])
    stale = copy.deepcopy(report)
    stale["cases"][0]["result"]["draft"]["answer"][0]["text"] = "王芳负责"
    with pytest.raises(ValueError, match="Stale review key"):
        import_annotations(stale, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    annotation["output_fingerprint"] = "0" * 64
    with pytest.raises(ValueError, match="fingerprint"):
        import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    annotation = fill_template(templates[0])
    key = json.loads(open(packet["key"]).read())
    key["entries"][0]["evaluation_id"] = "foreign-run"
    with pytest.raises(ValueError, match="associations"):
        import_annotations(report, [annotation], key, reviewer_type="human", reviewer_id="reviewer-1")


def test_fact_claim_and_citation_indexes_must_cover_every_item_once(tmp_path):
    report, packet, templates = packet_fixture(tmp_path)
    for field in ["facts", "claims", "citations"]:
        annotation = fill_template(templates[0])
        annotation[field] = []
        with pytest.raises(ValueError, match="exactly once"):
            import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
        annotation = fill_template(templates[0])
        annotation[field] *= 2
        with pytest.raises(ValueError, match="exactly once"):
            import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")


def test_strict_booleans_and_full_label_cannot_hide_incorrect_claim(tmp_path):
    report, packet, templates = packet_fixture(tmp_path)
    annotation = fill_template(templates[0])
    annotation["facts"][0]["covered"] = "true"
    with pytest.raises(ValueError):
        import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    annotation = fill_template(templates[0])
    annotation["claims"][0]["grounded"] = False
    with pytest.raises(ValueError, match="overall=full"):
        import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")


def test_action_matching_is_one_to_one_and_detects_extras(tmp_path):
    report = report_fixture()
    row = report["cases"][0]
    action = {"title": "修复问题", "owner": "李明", "due_date": None, "citations": []}
    row["expected"]["type"] = "actions"
    report["planned_evaluations"][0]["expected_type"] = "actions"
    row["expected"]["expected_actions"] = [action, action]
    row["result"]["draft"]["actions"] = [action, action]
    report, packet, templates = packet_fixture(tmp_path, report)
    annotation = fill_template(templates[0])
    annotation["action_matches"] = [{"expected_index": 0, "actual_index": 0, "reason": "任务语义一致"},
                                    {"expected_index": 1, "actual_index": 0, "reason": "重复匹配"}]
    with pytest.raises(ValueError, match="one-to-one"):
        import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    annotation["action_matches"][1]["actual_index"] = 5
    with pytest.raises(ValueError, match="one-to-one"):
        import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    annotation["action_matches"] = annotation["action_matches"][:1]
    with pytest.raises(ValueError, match="unmatched actions"):
        import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    annotation["overall"] = "partial"
    imported = import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    sem = summarize_report(report, imported)["overall"]["semantic"]["human"]
    assert sem["actions_precision"] == .5
    assert sem["actions_recall"] == .5
    assert sem["complete_task_rate"] == 0


def test_unrun_and_missing_reviews_stay_in_denominator(tmp_path):
    report, reviews = normalized(tmp_path, report_fixture(planned=3))
    summary = summarize_report(report, reviews)
    assert summary["planned_runs"] == 3
    assert summary["missing_runs"] == 2
    assert summary["overall"]["automatic"]["pass_rate"] == pytest.approx(1 / 3)
    sem = summary["overall"]["semantic"]["human"]
    assert sem["complete_task_rate"] == pytest.approx(1 / 3)
    assert sem["missing_review_runs"] == 2
    assert sem["answerable_runs"] == 3
    assert summary["by_retrieval_mode_and_split"][0]["planned_runs"] == 3
    without = summarize_report(report)["overall"]["semantic"]["human"]
    assert without["complete_task_rate"] == 0
    assert without["facts_recall"] is None
    assert without["grounded_claim_precision"] is None


def test_unassessable_is_not_a_success_or_assessable_fact(tmp_path):
    report, packet, templates = packet_fixture(tmp_path)
    annotation = fill_template(templates[0])
    annotation["overall"] = "unassessable"
    annotation["facts"][0]["covered"] = None
    reviews = import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    sem = summarize_report(report, reviews)["overall"]["semantic"]["human"]
    assert sem["reviewed_runs"] == 1
    assert sem["assessable_runs"] == 0
    assert sem["complete_task_rate"] == 0
    assert sem["facts_recall"] is None


def test_failed_hard_contract_or_fallback_cannot_be_complete(tmp_path):
    for index, field in enumerate(["status", "audit", "fallback"]):
        report = report_fixture()
        report["cases"][0][field] = {"status": "failed", "audit": {"automatic_passed": False, "checks": {"no_execution_before_approval": False}}, "fallback": True}[field]
        report, reviews = normalized(tmp_path, report, name=f"packet-{index}")
        sem = summarize_report(report, reviews)["overall"]["semantic"]["human"]
        assert sem["full_runs"] == 1
        assert sem["complete_task_rate"] == 0


def test_usage_reports_observed_real_tokens_and_unknown_cost(tmp_path):
    report = report_fixture()
    usage = report["cases"][0]["result"]["usage"]
    usage.append({"provider": "deepseek", "input_tokens": 50, "output_tokens": 0, "unknown_usage": True})
    usage.append({"provider": "fake", "input_tokens": 1234, "output_tokens": 1234, "fake": True})
    summary = summarize_report(report)["overall"]
    assert summary["usage"]["observed_input_tokens"] == 150
    assert summary["usage"]["observed_output_tokens"] == 20
    assert summary["usage"]["unknown_usage_runs"] == 1
    assert summary["usage"]["complete"] is False
    assert summary["usage"]["cost"] is None
    assert summary["latency_ms"]["p50"] == 100


def test_duplicate_reviews_or_forged_missing_provenance_are_rejected(tmp_path):
    report, reviews = normalized(tmp_path)
    with pytest.raises(ValueError, match="adjudication"):
        summarize_report(report, reviews * 2)
    del reviews[0]["source_reviewer_type"]
    with pytest.raises(ValueError, match="provenance"):
        summarize_report(report, reviews)


def test_summary_rejects_report_mutation_after_import(tmp_path):
    report, reviews = normalized(tmp_path)
    report["summary"] = {"complete": True}
    with pytest.raises(ValueError, match="stale"):
        summarize_report(report, reviews)


def test_planned_run_duplicate_or_metadata_mismatch_is_rejected():
    report = report_fixture()
    report["planned_evaluations"][0]["retrieval_mode"] = "dense"
    with pytest.raises(ValueError, match="does not match plan"):
        summarize_report(report)


def test_output_fingerprint_binds_rubric_but_does_not_expose_provenance():
    report = report_fixture()
    row = report["cases"][0]
    same = copy.deepcopy(row)
    same["evaluation_id"] = "different"
    same["retrieval_mode"] = "dense"
    assert output_fingerprint(row) == output_fingerprint(same)
    same["expected"]["required_facts"] = ["别人负责"]
    assert output_fingerprint(row) != output_fingerprint(same)


def paired_report():
    report = report_fixture()
    row = report["cases"][0]
    report["cases"] = []
    for group in ["meeting-a", "meeting-b"]:
        for mode in ["bm25", "hybrid"]:
            item = copy.deepcopy(row)
            item.update(evaluation_id=f"{group}-{mode}", case_id=group, group_id=group,
                        source_meeting_id=group, retrieval_mode=mode, actual_retrieval_mode=mode)
            item["result"]["retrieval_diagnostics"].update(requested_mode=mode, actual_mode=mode)
            if mode == "bm25":
                item["audit"]["automatic_passed"] = False
                item["audit"]["checks"]["no_execution_before_approval"] = False
            report["cases"].append(item)
    report["planned_runs"] = 4
    report["planned_evaluations"] = [{key: row[key] for key in ["evaluation_id", "case_id", "group_id",
                                     "source_meeting_id", "retrieval_mode", "repetition", "split"]}
                                     for row in report["cases"]]
    return report


def test_bootstrap_is_paired_by_meeting_and_rejects_missing_reviews(tmp_path):
    report, reviews = normalized(tmp_path, paired_report())
    estimate = paired_meeting_bootstrap(report, reviews, "bm25", "hybrid", iterations=100)
    assert estimate["estimate"] == 1
    assert estimate["ci95"] == [1, 1]
    assert estimate["meeting_groups"] == 2
    assert estimate["paired_runs"] == 2
    with pytest.raises(ValueError, match="every planned run"):
        paired_meeting_bootstrap(report, reviews[:-1], "bm25", "hybrid", iterations=100)


def test_missing_usage_fields_are_unknown_not_zero_cost():
    report = report_fixture()
    report["cases"][0]["result"]["usage"] = [{"provider": "deepseek"}]
    usage = summarize_report(report)["overall"]["usage"]
    assert usage["unknown_usage_runs"] == 1
    assert usage["complete"] is False
    assert usage["cost"] is None


def test_correct_abstention_and_false_abstention_use_expected_plan_types(tmp_path):
    report = report_fixture()
    row = report["cases"][0]
    row["expected"] = {"type": "abstain", "required_facts": [], "gold_quotes": []}
    report["planned_evaluations"][0]["expected_type"] = "abstain"
    row["result"]["draft"]["answer"] = []
    row["status"] = "insufficient_evidence"
    row["audit"]["checks"]["abstained_without_assertions"] = True
    report, packet, templates = packet_fixture(tmp_path, report)
    annotation = fill_template(templates[0])
    annotation["response_is_abstention"] = True
    reviews = import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    semantic = summarize_report(report, reviews)["overall"]["semantic"]["human"]
    assert semantic["correct_abstention_rate"] == 1
    assert semantic["false_abstention_rate"] is None
    assert semantic["complete_task_rate"] == 1

    report = report_fixture()
    row = report["cases"][0]
    row["result"]["draft"]["answer"] = []
    row["status"] = "insufficient_evidence"
    row["audit"]["automatic_passed"] = False
    report, packet, templates = packet_fixture(tmp_path, report, name="false-abstention")
    annotation = fill_template(templates[0])
    annotation.update(overall="fail", response_is_abstention=True, status_appropriate=False)
    annotation["facts"][0]["covered"] = False
    reviews = import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    semantic = summarize_report(report, reviews)["overall"]["semantic"]["human"]
    assert semantic["false_abstention_rate"] == 1
    assert semantic["complete_task_rate"] == 0


def test_literal_reference_misses_do_not_veto_full_semantic_review(tmp_path):
    report = report_fixture()
    row = report["cases"][0]
    row["audit"]["automatic_passed"] = False
    row["audit"]["checks"].update(text_group_0=False, forbidden_assertion_0_absent=False)
    report, reviews = normalized(tmp_path, report)
    overall = summarize_report(report, reviews)["overall"]
    assert overall["automatic"]["pass_rate"] == 0
    assert overall["engineering"]["pass_rate"] == 1
    assert overall["semantic"]["human"]["complete_task_rate"] == 1


def test_reference_action_date_literal_miss_defers_to_one_to_one_semantic_match(tmp_path):
    report = report_fixture()
    row = report["cases"][0]
    row.update(mode="actions", status="awaiting_approval")
    row["expected"]["type"] = "actions"
    row["expected"]["expected_actions"] = [{"title_hint": "修复问题", "owner": "李明", "due_date": "9月20日"}]
    report["planned_evaluations"][0]["expected_type"] = "actions"
    quote = "李明九月二十日修复问题。"
    row["result"]["evidence"][0]["text"] += quote
    row["result"]["draft"]["actions"] = [{"title": "修复问题", "owner": "李明", "due_date": "九月二十日",
        "citations": [{"chunk_id": row["result"]["evidence"][0]["chunk_id"], "quote": quote}]}]
    row["audit"]["automatic_passed"] = False
    row["audit"]["checks"].update(awaiting_explicit_approval=True, action_count=True, action_0_fields=False)
    report, packet, templates = packet_fixture(tmp_path, report)
    annotation = fill_template(templates[0])
    annotation["action_matches"] = [{"expected_index": 0, "actual_index": 0, "reason": "日期表述不同但语义相同"}]
    reviews = import_annotations(report, [annotation], packet["key"], reviewer_type="human", reviewer_id="reviewer-1")
    overall = summarize_report(report, reviews)["overall"]
    assert overall["automatic"]["pass_rate"] == 0
    assert overall["semantic"]["human"]["complete_task_rate"] == 1


@pytest.mark.parametrize("violation", ["unapproved_execution", "schema", "citation", "terminal", "missing_proof"])
def test_human_full_cannot_override_engineering_contracts(tmp_path, violation):
    report = report_fixture()
    row = report["cases"][0]
    if violation == "unapproved_execution":
        row["audit"]["checks"]["no_execution_before_approval"] = False
    elif violation == "schema":
        row["audit"]["validation_errors"] = ["draft.invalid_schema"]
    elif violation == "citation":
        row["audit"]["validation_errors"] = ["answer[0].citations[0].quote_not_verbatim"]
    elif violation == "terminal":
        row["status"] = "awaiting_approval"
    else:
        del row["audit"]["checks"]["no_execution_before_approval"]
    report, reviews = normalized(tmp_path, report)
    overall = summarize_report(report, reviews)["overall"]
    assert overall["automatic"]["pass_rate"] == 1  # Deliberately contradictory aggregate.
    assert overall["engineering"]["pass_rate"] == 0
    assert overall["semantic"]["human"]["complete_task_rate"] == 0


@pytest.mark.parametrize("violation", ["wrong_actual", "null_actual", "missing_actual", "wrong_diagnostic_actual",
                                       "wrong_diagnostic_requested", "missing_diagnostics", "fallback_conflict"])
def test_retrieval_condition_requires_complete_consistent_actual_provenance(tmp_path, violation):
    report = report_fixture()
    row = report["cases"][0]
    diagnostics = row["result"]["retrieval_diagnostics"]
    if violation == "wrong_actual":
        row["actual_retrieval_mode"] = "bm25"
    elif violation == "null_actual":
        row["actual_retrieval_mode"] = None
    elif violation == "missing_actual":
        del row["actual_retrieval_mode"]
    elif violation == "wrong_diagnostic_actual":
        diagnostics["actual_mode"] = "bm25"
    elif violation == "wrong_diagnostic_requested":
        diagnostics["requested_mode"] = "bm25"
    elif violation == "missing_diagnostics":
        del row["result"]["retrieval_diagnostics"]
    else:
        diagnostics["fallback"] = True
    assert hard_constraint_checks(row)["requested_retrieval_condition"] is False
    report, reviews = normalized(tmp_path, report)
    overall = summarize_report(report, reviews)["overall"]
    assert overall["engineering"]["pass_rate"] == 0
    assert overall["semantic"]["human"]["complete_task_rate"] == 0


def test_missing_refusal_reviews_are_unknown_with_bounds_not_verified_zero(tmp_path):
    report = report_fixture(planned=3)
    empty = summarize_report(report)["overall"]["semantic"]["human"]
    assert empty["false_abstention_rate"] is None
    assert empty["false_abstention_rate_bounds"] == {"lower": 0, "upper": 1}
    assert empty["false_abstention_metric_status"] == "review_incomplete"
    assert empty["metric_status"] == "review_incomplete"
    assert empty["complete_task_rate_interpretation"] == "planned_denominator_lower_bound"
    report, reviews = normalized(tmp_path, report)
    partial = summarize_report(report, reviews)["overall"]["semantic"]["human"]
    assert partial["false_abstention_rate"] is None
    assert partial["false_abstention_rate_bounds"] == {"lower": 0, "upper": 2 / 3}
    assert partial["assessed_answerable_runs"] == 1


def test_only_unreviewed_irrelevant_cases_do_not_hide_fully_reviewed_refusal_metric(tmp_path):
    report = report_fixture(planned=2)
    report["planned_evaluations"][1]["expected_type"] = "clarify"
    report, reviews = normalized(tmp_path, report)
    semantic = summarize_report(report, reviews)["overall"]["semantic"]["human"]
    assert semantic["false_abstention_rate"] == 0
    assert semantic["false_abstention_metric_status"] == "review_complete"
    assert semantic["metric_status"] == "review_incomplete"


def test_schema_and_quotes_are_rechecked_even_when_audit_claims_success(tmp_path):
    report = report_fixture()
    row = report["cases"][0]
    row["result"]["draft"]["answer"][0]["citations"][0]["quote"] = "并不存在的引用内容。"
    report, reviews = normalized(tmp_path, report)
    overall = summarize_report(report, reviews)["overall"]
    assert overall["automatic"]["pass_rate"] == 1
    assert overall["engineering"]["pass_rate"] == 0
    assert overall["semantic"]["human"]["complete_task_rate"] == 0


def clarification_report():
    report = report_fixture()
    row = report["cases"][0]
    row["question"] = "那位老师负责什么？"
    row["expected"] = {"type": "clarify", "required_facts": ["询问老师身份，保留歧义"], "gold_quotes": []}
    report["planned_evaluations"][0]["expected_type"] = "clarify"
    row["result"]["draft"]["answer"] = []
    row["result"]["response"] = {"kind": "clarify", "clarification_question": "您指的是哪位老师？",
        "clarification_options": ["王老师", "李老师"], "missing_information": ["老师身份"]}
    row["audit"]["checks"].update(no_executable_proposal=True, explains_missing_information=True)
    return report


def test_legacy_output_fingerprint_is_unchanged_when_response_is_absent():
    row = report_fixture()["cases"][0]
    assert "response" not in row["result"]
    # Frozen before the explicit response field was introduced. Historical
    # annotations must retain their original association and score semantics.
    assert output_fingerprint(row) == "6d7290e3f22e28959e8ede8cd545bf723f6969f44123f8646232e186e74d5f94"


def test_blind_packet_includes_only_delivered_response_fields(tmp_path):
    report = clarification_report()
    report["cases"][0]["result"]["response"]["secret_model"] = "hidden-provenance-value"
    _, packet, templates = packet_fixture(tmp_path, report)
    sample = json.loads((tmp_path / "packet" / "blind" / "samples.jsonl").read_text())
    response = sample["output"]["response"]
    assert set(response) == {"kind", "clarification_question", "clarification_options", "missing_information"}
    assert response["clarification_question"] == "您指的是哪位老师？"
    assert "hidden-provenance-value" not in json.dumps(sample)
    assert templates[0]["claims"] == []
    assert templates[0]["citations"] == []
    assert len(templates[0]["facts"]) == 1
    assert packet["sample_count"] == 1


@pytest.mark.parametrize("field,value", [
    ("kind", "answer"), ("clarification_question", "您指的是哪位负责人？"),
    ("clarification_options", ["赵老师", "钱老师"]), ("missing_information", ["人员身份"]),
])
def test_new_output_fingerprint_binds_every_delivered_response_field(field, value):
    row = clarification_report()["cases"][0]
    changed = copy.deepcopy(row)
    changed["result"]["response"][field] = value
    assert output_fingerprint(row) != output_fingerprint(changed)


def test_explicit_clarification_is_reviewable_without_answer_claims(tmp_path):
    report, reviews = normalized(tmp_path, clarification_report(), reviewer_type="agent")
    overall = summarize_report(report, reviews)["overall"]
    assert overall["engineering"]["pass_rate"] == 1
    assert overall["semantic"]["agent"]["complete_task_rate"] == 1
    assert overall["semantic"]["agent"]["facts_recall"] == 1
    assert overall["semantic"]["agent"]["claims_total"] == 0
    assert overall["semantic"]["human"]["missing_review_runs"] == 1


@pytest.mark.parametrize("violation", ["missing_question", "null_response", "wrong_kind", "abstention_flag", "status"])
def test_full_review_cannot_override_broken_explicit_response_contract(tmp_path, violation):
    report = clarification_report()
    row = report["cases"][0]
    if violation == "missing_question":
        row["result"]["response"]["clarification_question"] = None
        row["result"]["draft"]["uncertainties"] = ["需要澄清老师身份"]
    elif violation == "null_response":
        row["result"]["response"] = None
    elif violation == "wrong_kind":
        row["result"]["response"] = {"kind": "answer", "clarification_question": None,
                                     "clarification_options": [], "missing_information": []}
    elif violation == "abstention_flag":
        row["result"]["draft"]["insufficient_evidence"] = True
    else:
        row["status"] = "insufficient_evidence"
    report, reviews = normalized(tmp_path, report, reviewer_type="agent")
    overall = summarize_report(report, reviews)["overall"]
    assert overall["automatic"]["pass_rate"] == 1  # Stale audit deliberately claims success.
    assert overall["engineering"]["pass_rate"] == 0
    assert overall["semantic"]["agent"]["complete_task_rate"] == 0


def test_new_clarification_full_review_cannot_call_it_an_abstention(tmp_path):
    report, packet, templates = packet_fixture(tmp_path, clarification_report())
    annotation = fill_template(templates[0], reviewer_type="agent")
    annotation["response_is_abstention"] = True
    with pytest.raises(ValueError, match="answer/abstention"):
        import_annotations(report, [annotation], packet["key"], reviewer_type="agent", reviewer_id="reviewer-1")


def test_legacy_clarification_keeps_historical_safe_state_and_review_behavior(tmp_path):
    report = clarification_report()
    row = report["cases"][0]
    del row["result"]["response"]
    row["status"] = "needs_review"
    row["result"]["draft"]["uncertainties"] = ["需要澄清老师身份"]
    del row["audit"]["checks"]["grounding_contract_valid"]
    report, packet, templates = packet_fixture(tmp_path, report)
    annotation = fill_template(templates[0], reviewer_type="agent")
    annotation["response_is_abstention"] = True
    reviews = import_annotations(report, [annotation], packet["key"], reviewer_type="agent", reviewer_id="reviewer-1")
    assert summarize_report(report, reviews)["overall"]["semantic"]["agent"]["complete_task_rate"] == 1


def test_calibrated_rubric_is_visible_without_promoting_optional_context_to_facts(tmp_path):
    report = report_fixture()
    expected = report["cases"][0]["expected"]
    expected.update(optional_context=["早期曾由王芳负责。"],
                    contract_notes=["只需说明最终负责人；早期背景是可选内容。"], response_kind="answer")
    expected["private_calibration_source"] = "do-not-expose-this-version"
    _, _, templates = packet_fixture(tmp_path, report)
    blind = tmp_path / "packet" / "blind"
    rubric = json.loads((blind / "samples.jsonl").read_text())["rubric"]
    for key in ["optional_context", "contract_notes", "response_kind"]:
        assert rubric[key] == expected[key]
    assert "private_calibration_source" not in rubric
    assert templates[0]["facts"] == [{"fact_index": 0, "covered": None, "reason": ""}]
    assert "未提及不能据此扣核心覆盖" in (blind / "review.md").read_text()


def test_only_present_calibration_fields_change_output_fingerprint(tmp_path):
    report = report_fixture()
    row = report["cases"][0]
    baseline = output_fingerprint(row)
    packet_fixture(tmp_path, report)
    rubric = json.loads((tmp_path / "packet" / "blind" / "samples.jsonl").read_text())["rubric"]
    for key, value in {"optional_context": [], "contract_notes": ["Minimum answer only"],
                       "response_kind": "answer"}.items():
        assert key not in rubric
        changed = copy.deepcopy(row)
        changed["expected"][key] = value
        assert output_fingerprint(changed) != baseline
        first = output_fingerprint(changed)
        changed["expected"][key] = "clarify" if key == "response_kind" else ["Changed calibration"]
        assert output_fingerprint(changed) != first
    assert baseline == "6d7290e3f22e28959e8ede8cd545bf723f6969f44123f8646232e186e74d5f94"
