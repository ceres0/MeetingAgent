#!/usr/bin/env python3
"""Offline A/D/Oracle FX08 and read-only B/C/D aspect diagnostics on FX01.

Each measured arm imports its own frozen application source in a new process,
runs the real Workflow and SQLite Store, and uses the same source-only parser
and scripted reviewer. This is an engineering diagnostic, never an L4 claim.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ACTION_PATTERN = r'确认由(成员\d+)完成“([^”]+)”'
REPO = Path(__file__).resolve().parents[1]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def source_hashes(root):
    return {str(path.relative_to(root)): sha256(path.read_bytes())
            for path in sorted((root / "src/meeting_agent").rglob("*.py"))
            if not path.name.startswith("._")}


def deny_network(*_args, **_kwargs):
    raise RuntimeError("offline comparison forbids socket connections")


def isolated_environment():
    prefixes = ("AGENT_", "DEEPSEEK_", "MIMO_", "CODEX_", "JEV_", "EMBEDDING_",
                "OLLAMA_", "QDRANT_", "HARNESS_", "OPENAI_", "LANGCHAIN_", "LANGSMITH_")
    result = {key: value for key, value in os.environ.items()
              if not key.startswith(prefixes)
              and not any(word in key.upper() for word in ("API_KEY", "TOKEN", "SECRET", "PASSWORD"))}
    result.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONHASHSEED="0")
    result.pop("PYTHONPATH", None)
    return result


def run_worker(args):
    socket.socket.connect = deny_network
    socket.socket.connect_ex = deny_network
    socket.create_connection = deny_network
    sys.path.insert(0, str(args.source_root / "src"))
    import meeting_agent
    from meeting_agent import provider
    from meeting_agent.config import Settings
    from meeting_agent.evidence_units import build_evidence_units
    from meeting_agent.hybrid_retrieval import RetrievalService
    from meeting_agent.schemas import ApprovalRequest, Chunk, MeetingInput, RunRequest
    from meeting_agent.storage import Store
    from meeting_agent.workflow import Workflow

    if not Path(meeting_agent.__file__).resolve().is_relative_to(args.source_root.resolve()):
        raise RuntimeError("worker imported the wrong application source")
    legacy = args.worker == "A"
    fixture = json.loads(args.fixture_file.read_text())["meetings"]
    fixture = next(item for item in fixture if item["id"] == args.scenario)
    if fixture.get("synthetic") is not True:
        raise ValueError("comparison only permits the supplied synthetic fixture")
    if args.scenario == "FX01":
        run_qa_worker(args, fixture)
        return
    calls = []

    class SourceOnlyModel:
        supports_attempt_hook = True
        review_all_replies = True

        def _configuration(self):
            return {"provider": "scripted-offline", "model": "source-regex-fx08-v1"}

        def complete(self, stage, payload):
            started = time.perf_counter()
            before_attempt = getattr(provider, "_before_attempt", None)
            if before_attempt:
                before_attempt(stage, 1, {})
            units = payload.get("evidence_units") or build_evidence_units(
                payload.get("evidence", []), max_unit_chars=400)
            row = {"stage": stage, "attempt": 1, "source_inputs": [{
                "char_start": unit["char_start"], "char_end": unit["char_end"], "quote": unit["quote"],
            } for unit in units]}
            # This parser receives only the actual model-call payload, never
            # the meeting fixture, gold labels, or a precomputed complete list.
            if stage == "plan":
                output = {"queries": [payload["question"][:300], "行动 负责人 截止"],
                          "aspects": [], "rationale": "fixed offline action retrieval queries"}
            elif stage in {"review", "review_batch", "coverage_check"}:
                output = {"assessment": "complete", "missing_aspects": [],
                          "rationale": "scripted reviewer; not a semantic quality judgment"}
                if stage != "coverage_check":
                    output["issues"] = []
            elif stage == "reconcile_actions":
                output = {"actions": payload["candidates"]}
            elif stage in {"draft", "extract_window"}:
                actions = []
                for unit in units:
                    for match in re.finditer(ACTION_PATTERN, unit["quote"]):
                        citation = {"chunk_id": unit["chunk_id"], "quote": unit["quote"]}
                        action = {"title": match[2], "owner": match[1], "due_date": None,
                                  "citations": [citation]}
                        if not legacy:
                            citation.update({key: unit[key] for key in (
                                "meeting_id", "workspace_id", "source_revision", "char_start",
                                "char_end", "line_start", "line_end") if key in unit})
                            citation["evidence_id"] = unit["unit_id"]
                            action.update(semantic_status="confirmed", condition=None,
                                field_support={field: {"origin": "meeting_explicit", "support": "supported",
                                                      "supporting_evidence_ids": [unit["unit_id"]]}
                                               for field in ("title", "owner")})
                        actions.append(action)
                output = {"actions": actions, "answer": [], "uncertainties": [],
                          "insufficient_evidence": not actions and stage == "draft"}
            else:
                raise ValueError("unsupported comparison stage")
            row["action_count"] = len(output.get("actions", []))
            row["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 6)
            calls.append(row)
            return output, {"provider": "scripted-offline", "model": "source-regex-fx08-v1",
                            "requests": 1, "input_tokens": None, "output_tokens": None,
                            "unknown_usage": True, "latency_ms": row["elapsed_ms"]}

    raw_settings = json.loads(args.config_file.read_text())["runtime_resolved"]
    settings_values = {key: value for key, value in raw_settings.items()
                       if key in Settings.model_fields and key not in {"provider", "data_dir"}}
    settings = Settings(_env_file=None, **settings_values, provider="fake", data_dir=args.work_dir)
    store = Store(args.work_dir / "business.db")
    model = SourceOnlyModel()
    retriever = RetrievalService(settings)
    flow = None
    try:
        source = {"title": fixture["title"], "transcript": fixture["source_text"],
                  "meeting_date": fixture["meeting_datetime"][:10],
                  "meeting_timezone": fixture["meeting_timezone"]}
        meeting = store.create_meeting("comparison", MeetingInput(**{
            key: value for key, value in source.items() if key in MeetingInput.model_fields}))

        class OracleEvidence:
            """Explicit source-selected action sentences; no expected output data."""
            def __init__(self):
                self.settings = settings

            def retrieve(self, _workspace, _meeting_id, _chunks, _question, _queries, **_kwargs):
                evidence = []
                offset = 0
                for line_number, line in enumerate(meeting["transcript"].splitlines(keepends=True), 1):
                    if re.search(ACTION_PATTERN, line):
                        evidence.append(Chunk(chunk_id=f"oracle-line-{line_number}",
                            workspace_id="comparison", meeting_id=meeting["meeting_id"],
                            source_revision=meeting["source_revision"], ordinal=len(evidence), text=line,
                            char_start=offset, char_end=offset + len(line),
                            line_start=line_number, line_end=line_number))
                    offset += len(line)
                return evidence, {"mode": "oracle_source_sentences", "context_chars": sum(len(c.text) for c in evidence),
                                  "candidate_count": len(evidence), "not_a_production_retrieval_arm": True}

        options = {"max_context_chars": settings.max_context_chars,
                   "retriever": OracleEvidence() if args.worker == "Oracle" else retriever}
        if not legacy:
            options.update(refactor_enabled=True, scan_window_chars=800, scan_overlap_chars=120,
                           max_scan_windows=128, max_model_calls=512)
        flow = Workflow(store, model, args.work_dir / "checkpoints.db", **options)
        request = {"meeting_id": meeting["meeting_id"], "question": fixture["queries"][0],
                   "mode": "actions", "idempotency_key": "comparison-fx08"}
        if not legacy:
            request["task_type"] = "targeted_actions" if args.worker == "Oracle" else "full_actions"
        started = time.perf_counter()
        run = flow.start("comparison", RunRequest(**request))
        start_elapsed = (time.perf_counter() - started) * 1000
        proposal = store.get_proposal("comparison", run["run_id"])
        actions = proposal["actions"] if proposal else run.get("result", {}).get("draft", {}).get("actions", [])
        approval_result = {"executed": False, "reason": "no_reviewable_proposal"}
        if proposal and run["status"] == "awaiting_approval":
            approval_args = {"proposal_hash": proposal["proposal_hash"], "decision": "approve"}
            if not legacy:
                approval_args["revision"] = proposal["revision"]
            approval = ApprovalRequest(**approval_args)
            keywords = {"actor_id": "offline-comparison"} if "actor_id" in inspect.signature(flow.resume).parameters else {}
            approved = flow.resume("comparison", run["run_id"], approval, **keywords)
            before = len(store.list_tasks("comparison"))
            repeated = flow.resume("comparison", run["run_id"], approval, **keywords)
            approval_result = {"executed": approved["status"] == "completed", "status": approved["status"],
                               "task_count": before, "repeat_status": repeated["status"],
                               "new_tasks_on_repeated_approval": len(store.list_tasks("comparison")) - before}
        result = {"arm": args.worker, "fixture_id": "FX08", "execution_status": "offline_executed",
                  "run_id": run["run_id"], "status_before_approval": run["status"],
                  "source_revision": meeting.get("source_revision"), "actions": actions,
                  "coverage": run.get("result", {}).get("coverage"),
                  "retrieval_diagnostics": run.get("result", {}).get("retrieval_diagnostics"),
                  "budget": run.get("result", {}).get("budget"), "model_input_log": calls,
                  "timing": {"start_to_proposal_ms": round(start_elapsed, 3)},
                  "approval": approval_result,
                  "event_counts": dict(Counter(event["event"] for event in store.list_events("comparison", run["run_id"]))),
                  "configuration": {"base_retrieval": settings_values,
                                    "provider_override": "same offline source parser in every arm",
                                    "max_context_chars": settings.max_context_chars,
                                    "source_policy": "source-only regex; gold labels never enter model calls"}}
        args.worker_output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    finally:
        if flow is not None:
            flow.close()
        retriever.close()
        store.close()


def run_qa_worker(args, fixture):
    """A diagnostic B switch suppresses retrieval, never a safety validator."""
    from meeting_agent.config import Settings
    from meeting_agent.evidence_units import build_evidence_units
    from meeting_agent.provider import _before_attempt
    from meeting_agent.schemas import Chunk, MeetingInput, RunRequest
    from meeting_agent.semantic_dates import derive_due_date
    from meeting_agent.storage import Store
    from meeting_agent.workflow import Workflow

    raw_settings = json.loads(args.config_file.read_text())["runtime_resolved"]
    values = {key: value for key, value in raw_settings.items()
              if key in Settings.model_fields and key not in {"provider", "data_dir"}}
    settings = Settings(_env_file=None, **values, provider="fake", data_dir=args.work_dir)
    store = Store(args.work_dir / "business.db")
    calls, retrieval_calls = [], []
    patterns = {"最终决定": r"确定([^。]+)正式上线", "原因": r"延后的原因是([^。]+)",
                "负责人": r"确认，([^，。]+)负责正式上线"}

    def facts_from_units(units):
        facts = {}
        for name, pattern in patterns.items():
            for unit in units:
                match = re.search(pattern, unit["quote"])
                if match:
                    facts[name] = (match, unit)
                    break
        return facts

    class AspectModel:
        supports_attempt_hook = True
        review_all_replies = True

        def _configuration(self):
            return {"provider": "scripted-offline", "model": "source-aspects-fx01-v1"}

        def complete(self, stage, payload):
            started = time.perf_counter()
            _before_attempt(stage, 1, {})
            units = build_evidence_units(payload.get("evidence", []), max_unit_chars=400)
            facts = facts_from_units(units)
            aspects = payload.get("aspects", [])
            missing = [aspect for aspect in aspects if aspect not in facts]
            if stage == "plan":
                question = payload["question"]
                aspects = [aspect for aspect, triggers in (
                    ("最终决定", ("最终", "何时")), ("原因", ("为什么", "原因")),
                    ("负责人", ("谁", "负责人"))) if any(word in question for word in triggers)]
                output = {"queries": [question[:300]], "aspects": aspects,
                          "rationale": "derive requested aspects from question words only"}
            elif stage == "coverage_check":
                output = {"assessment": "incomplete" if missing else "complete",
                          "missing_aspects": missing, "rationale": "source-pattern coverage on actual input"}
            elif stage == "draft":
                claims = []
                for aspect, (match, unit) in facts.items():
                    text = match[0]
                    support = {"origin": "meeting_explicit", "support": "supported",
                               "supporting_evidence_ids": [unit["unit_id"]]}
                    if aspect == "最终决定":
                        derived = derive_due_date(match[1], payload.get("meeting_date"), payload.get("meeting_timezone"))
                        if derived["due_date"] is not None:
                            text += "；规范日期：" + derived["due_date"]
                            support.update(origin="meeting_inferred", derivation=derived["due_date_derivation"])
                    citation = {key: unit[key] for key in (
                        "chunk_id", "quote", "meeting_id", "workspace_id", "source_revision",
                        "char_start", "char_end", "line_start", "line_end")}
                    citation["evidence_id"] = unit["unit_id"]
                    claims.append({"text": text, "citations": [citation], "field_support": {"text": support}})
                output = {"answer": claims, "actions": [], "insufficient_evidence": not claims,
                          "uncertainties": ["未提供直接原文：" + aspect for aspect in missing]}
            elif stage == "review":
                # Review both actual source and actual generated text with the
                # same rules in B/C/D; no reference answer enters this call.
                answer = "\n".join(claim["text"] for claim in payload["draft"]["answer"])
                missing = [aspect for aspect in aspects
                           if aspect not in facts or not re.search(patterns[aspect], answer)]
                output = {"assessment": "incomplete" if missing else "complete",
                          "missing_aspects": missing, "rationale": "same source/draft pattern audit in all QA arms",
                          "issues": [{"code": "missing_required", "detail": "缺少问题要求的直接原文：" + aspect,
                                      "error_type": "evidence_gap", "suggested_action": "supplement"}
                                     for aspect in missing]}
            else:
                raise ValueError("QA diagnostic must not enter action or approval model stages")
            row = {"stage": stage, "attempt": 1, "source_inputs": [{
                "char_start": unit["char_start"], "char_end": unit["char_end"], "quote": unit["quote"],
            } for unit in units], "output": output,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 6)}
            calls.append(row)
            return output, {"provider": "scripted-offline", "model": "source-aspects-fx01-v1",
                            "requests": 1, "input_tokens": None, "output_tokens": None,
                            "unknown_usage": True, "latency_ms": row["elapsed_ms"]}

    class ControlledRetriever:
        def __init__(self, meeting):
            self.settings = settings
            self.meeting = meeting

        def retrieve(self, _workspace, _meeting_id, _chunks, _question, queries, **_kwargs):
            round_number = len(retrieval_calls) + 1
            evidence, offset = [], 0
            for number, line in enumerate(self.meeting["transcript"].splitlines(keepends=True), 1):
                # Controlled retrieval failure: round one contains the explicit
                # decision. Round two contains only source responsibility/reason
                # sentences; every arm receives exactly the same rules.
                selected = (re.search(r"主持人：确定.*正式上线", line) is not None if round_number == 1
                            else re.search(r"我负责.*正式上线操作|确认，.*负责正式上线|延后的原因是", line) is not None)
                if selected:
                    evidence.append(Chunk(chunk_id=f"controlled-line-{number}",
                        workspace_id="comparison", meeting_id=self.meeting["meeting_id"],
                        source_revision=self.meeting["source_revision"], ordinal=number - 1, text=line,
                        char_start=offset, char_end=offset + len(line), line_start=number, line_end=number))
                offset += len(line)
            retrieval_calls.append({"round": round_number, "queries": queries,
                                    "delivered_source": [chunk.model_dump(mode="json") for chunk in evidence]})
            return evidence, {"mode": "controlled_source_sentence_diagnostic", "round": round_number,
                              "context_chars": sum(len(chunk.text) for chunk in evidence)}

    class SupplementDisabled(Exception):
        def __init__(self, gaps):
            self.gaps = gaps

    class DiagnosticNoSupplementWorkflow(Workflow):
        def _check_aspect_coverage(self, state, evidence, diagnostics):
            source = self._assert_source(state)
            self._event(state, "comparison.aspect_probe_disabled", {"diagnostic_only": True})
            return {"evidence": [{**item, "workspace_id": state["workspace_id"],
                                  "source_revision": source["source_revision"]} for item in evidence],
                    "retrieval_diagnostics": diagnostics, "review_required": True,
                    "evidence_gaps": [], "supplemental_retrieval_rounds_used": 0}

        def _supplement(self, state, evidence, gaps):
            self._event(state, "comparison.supplement_disabled", {"gaps": gaps, "diagnostic_only": True})
            raise SupplementDisabled(gaps)

        def _review(self, state):
            try:
                return super()._review(state)
            except SupplementDisabled as exc:
                # Production review and its schema checks already ran. A gap
                # requiring a disabled retrieval stops safely; it never becomes
                # a pass or a fabricated complete answer. All hard validators,
                # source checks, budget reservations and authorization stay on.
                return {"status": "needs_review", "next_step": "end", "evidence_gaps": exc.gaps,
                        "validation_errors": ["diagnostic.evidence_gap_without_supplement"],
                        "coverage_review": {"assessment": "incomplete", "missing_aspects": exc.gaps,
                                            "rationale": "diagnostic retrieval suppression; production reviewer rejected missing evidence"}}

    flow = None
    try:
        meeting = store.create_meeting("comparison", MeetingInput(title=fixture["title"],
            transcript=fixture["source_text"], meeting_date=fixture["meeting_datetime"][:10],
            meeting_timezone=fixture["meeting_timezone"]))
        model = AspectModel()
        kind = DiagnosticNoSupplementWorkflow if args.worker == "B" else Workflow
        flow = kind(store, model, args.work_dir / "checkpoints.db", refactor_enabled=True,
                    retriever=ControlledRetriever(meeting), max_context_chars=settings.max_context_chars)
        started = time.perf_counter()
        run = flow.start("comparison", RunRequest(meeting_id=meeting["meeting_id"],
                        question=fixture["queries"][0], mode="qa", task_type="aspect_qa"))
        elapsed = round((time.perf_counter() - started) * 1000, 3)
        assert store.list_tasks("comparison") == []
        assert store.get_proposal("comparison", run["run_id"]) is None
        assert store.list_proposal_versions("comparison", run["run_id"]) == []
        result = {"arm": args.worker, "fixture_id": "FX01", "execution_status": "offline_executed",
                  "run_id": run["run_id"], "status_before_approval": run["status"],
                  "source_revision": meeting["source_revision"], "actions": [], "coverage": None,
                  "draft": run.get("result", {}).get("draft", {}), "plan": run.get("result", {}).get("plan"),
                  "coverage_review": run.get("result", {}).get("coverage_review"),
                  "evidence_gaps": run.get("result", {}).get("evidence_gaps"),
                  "budget": run.get("result", {}).get("budget"),
                  "repair_count": run.get("result", {}).get("repair_count", 0),
                  "model_input_log": calls, "retrieval_input_log": retrieval_calls,
                  "timing": {"start_to_terminal_ms": elapsed},
                  "approval": {"executed": False, "reason": "QA is read-only", "task_count": 0, "proposal_count": 0},
                  "event_counts": dict(Counter(event["event"] for event in store.list_events("comparison", run["run_id"]))),
                  "configuration": {"provider": model._configuration(), "workflow_class": kind.__name__,
                      "diagnostic_only_switch": "disable aspect precheck and all supplemental retrieval" if args.worker == "B" else None,
                      "controlled_retrieval": "round 1 explicit decision sentence; round 2 source reason/responsibility sentences",
                      "production_workflow": args.worker != "B", "safety_validators_disabled": False,
                      "c_and_d_share_production_safety_path": True,
                      "max_context_chars": settings.max_context_chars,
                      "source_policy": "gold never enters model/retrieval payloads; regex reads delivered source only"}}
        args.worker_output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    finally:
        if flow is not None:
            flow.close()
        store.close()


def covers(intervals, start, end):
    cursor = start
    for left, right in sorted(intervals):
        if left <= cursor < right:
            cursor = right
        if cursor >= end:
            return True
    return False


def cost_metrics(calls):
    attempts = Counter(call["stage"] for call in calls)
    return {"scripted_model_attempts": sum(attempts.values()), "attempts_by_stage": dict(attempts),
            "stage_elapsed_ms": {stage: round(sum(call["elapsed_ms"] for call in calls
                                                  if call["stage"] == stage), 6) for stage in attempts},
            "input_tokens": None, "output_tokens": None, "cost_usd": None,
            "reason_unknown": "offline ModelPort has no tokenizer, provider usage, or billing response"}


def score_qa(result, fixture):
    gold = fixture["expected_facts"]
    answer = "\n".join(item["text"] for item in result["draft"].get("answer", []))
    date_match = re.search(r"规范日期：(\d{4}-\d{2}-\d{2})", answer)
    owner_match = re.search(r"确认，([^，。\n]+)负责正式上线", answer)
    reason_match = re.search(r"延后的原因是([^。\n]+)", answer)
    values = {"final_release_date": date_match[1] if date_match else None,
              "release_owner": owner_match[1] if owner_match else None,
              "reason": reason_match[1] if reason_match else None}
    fields = {name: {"expected": gold[name], "actual": value, "correct": value == gold[name]}
              for name, value in values.items()}
    correct = sum(row["correct"] for row in fields.values())
    provided = sum(value is not None for value in values.values())
    required = []
    decision = re.search(r"确定([^。]+)正式上线", fixture["source_text"])
    for name, quote in (("final_release_date", decision[0]), ("release_owner", gold["release_owner"] + "负责正式上线"),
                        ("reason", gold["reason"])):
        start = fixture["source_text"].index(quote)
        required.append({"field": name, "char_start": start, "char_end": start + len(quote), "quote": quote})
    evidence = {}
    for name, stages in (("generation", {"draft"}), ("review", {"review"})):
        inputs = [unit for call in result["model_input_log"] if call["stage"] in stages for unit in call["source_inputs"]]
        verified = all(fixture["source_text"][unit["char_start"]:unit["char_end"]] == unit["quote"] for unit in inputs)
        intervals = [(unit["char_start"], unit["char_end"]) for unit in inputs]
        delivered = [item for item in required if covers(intervals, item["char_start"], item["char_end"])]
        evidence[name] = {"source_offsets_verified": verified, "required_aspects": len(required),
                          "delivered_aspects": len(delivered),
                          "all_required_evidence_delivered": len(delivered) == len(required),
                          "missing_fields": [item["field"] for item in required if item not in delivered]}
    complete = correct == len(fields)
    result["metrics"] = {"metric_type": "QA required-fact diagnostics, not action precision/recall",
                         "precision": None, "recall": None,
                         "required_fact_precision": correct / provided if provided else None,
                         "required_fact_recall": correct / len(fields),
                         "fields": fields, "provided_facts": provided, "correct_facts": correct,
                         "output_completeness": "complete" if complete else "partial",
                         "necessary_evidence": evidence, "required_source_spans": required,
                         "all_required_evidence_delivered_to_generation_and_review": all(
                             row["source_offsets_verified"] and row["all_required_evidence_delivered"] for row in evidence.values()),
                         "physical_retrieval_calls": len(result["retrieval_input_log"]),
                         "physical_supplemental_retrieval_calls": max(0, len(result["retrieval_input_log"]) - 1),
                         "cost": cost_metrics(result["model_input_log"])}
    result["failure_attribution"] = None if complete else {
        "case_id": "FX01", "run_id": result["run_id"], "stage": "diagnostic_supplement_disabled",
        "missing_fields": [name for name, row in fields.items() if not row["correct"]],
        "evidence": evidence, "safe_terminal_status": result["status_before_approval"],
        "side_effects": result["approval"],
        "repair_reservation_note": "production reviewer may reserve a shared repair before this diagnostic refuses supplemental retrieval; the actual draft call count is logged separately"}
    if result["arm"] == "B":
        assert not complete and result["status_before_approval"] == "needs_review"
        assert len(result["retrieval_input_log"]) == 1
    else:
        assert complete and result["status_before_approval"] == "completed"
        assert len(result["retrieval_input_log"]) == 2
        assert result["budget"]["supplemental_retrievals"]["used"] == 1


def score(result, fixture):
    gold = fixture["expected_facts"]["actions"]
    expected = {(item["title"], item["owner"]): item for item in gold}
    actual = result["actions"]
    observed = Counter((item["title"], item["owner"]) for item in actual)
    matched = set(observed) & set(expected)
    matched_count = len(matched)
    metrics = {"expected_action_count": len(gold), "observed_action_count": len(actual),
               "correct_unique_action_count": matched_count,
               "precision": matched_count / len(actual) if actual else None,
               "recall": matched_count / len(gold),
               "missing_actions": [item for key, item in expected.items() if key not in matched],
               "unexpected_actions": [item for item in actual if (item["title"], item["owner"]) not in expected],
               "duplicate_count": sum(max(0, count - 1) for count in observed.values()), "fields": {}}
    for field, gold_field in (("owner", "owner"), ("due_date", "due_date"),
                              ("condition", "condition"), ("semantic_status", "status")):
        rows = [(item, expected[(item["title"], item["owner"])]) for item in actual
                if (item["title"], item["owner"]) in expected]
        represented = [(item, reference) for item, reference in rows if field in item]
        correct = sum(item[field] == reference.get(gold_field) for item, reference in represented)
        metrics["fields"][field] = {"matched_actions": len(rows), "represented": len(represented),
                                     "correct": correct, "accuracy": correct / len(represented) if represented else None}
    origins = [support.get("origin") for item in actual for support in item.get("field_support", {}).values()]
    metrics["fields"]["provenance"] = {"meeting_explicit": origins.count("meeting_explicit"),
                                         "human_origin_without_edit": sum(str(origin).startswith("human_") for origin in origins),
                                         "not_represented_in_legacy_schema": not origins}
    needed = []
    for item in gold:
        offset = 0
        for line in fixture["source_text"].splitlines(keepends=True):
            if item["title"] in line and item["owner"] in line:
                needed.append({"title": item["title"], "char_start": offset, "char_end": offset + len(line.rstrip())})
                break
            offset += len(line)
        else:
            raise ValueError("supplied golden action has no direct source sentence")
    evidence = {}
    for name, stages in (("generation", {"draft", "extract_window"}), ("review", {"review", "review_batch"})):
        inputs = [unit for call in result["model_input_log"] if call["stage"] in stages for unit in call["source_inputs"]]
        exact = all(fixture["source_text"][unit["char_start"]:unit["char_end"]] == unit["quote"] for unit in inputs)
        intervals = [(unit["char_start"], unit["char_end"]) for unit in inputs]
        covered = [span for span in needed if covers(intervals, span["char_start"], span["char_end"])]
        evidence[name] = {"source_offsets_verified": exact, "required_sentences": len(needed),
                          "covered_sentences": len(covered), "all_required_evidence_delivered": len(covered) == len(needed),
                          "missing_titles": [span["title"] for span in needed if span not in covered]}
    metrics["necessary_evidence"] = evidence
    metrics["all_required_evidence_delivered_to_generation_and_review"] = all(
        item["source_offsets_verified"] and item["all_required_evidence_delivered"] for item in evidence.values())
    metrics["cost"] = cost_metrics(result["model_input_log"])
    result["metrics"] = metrics
    result["failure_attribution"] = None if matched_count == len(gold) else {
        "case_id": "FX08", "run_id": result["run_id"], "stage": "retrieval_or_budget_selection",
        "evidence": evidence, "repair_counts": result.get("budget"),
        "side_effects": result["approval"],
        "interpretation": "missing action sentences never entered draft/review inputs; source parser is unchanged"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=REPO / "reports/refactor/comparison.json")
    parser.add_argument("--baseline-source-root", type=Path)
    parser.add_argument("--baseline-archive", type=Path, default=REPO / "reports/refactor/baseline/source-snapshot.tar.gz")
    parser.add_argument("--fixture-file", type=Path, default=REPO / "docs/refactor_plan/synthetic_meetings.json")
    parser.add_argument("--config-file", type=Path, default=REPO / "reports/refactor/baseline/configuration.json")
    parser.add_argument("--worker", choices=("A", "B", "C", "D", "Oracle"), help=argparse.SUPPRESS)
    parser.add_argument("--scenario", choices=("FX01", "FX08"), default="FX08", help=argparse.SUPPRESS)
    parser.add_argument("--source-root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--work-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--worker-output", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        run_worker(args)
        return
    fixtures = {item["id"]: item for item in json.loads(args.fixture_file.read_text())["meetings"]}
    with tempfile.TemporaryDirectory(prefix="meetingagent-comparison-") as temporary:
        work = Path(temporary)
        baseline = args.baseline_source_root
        if baseline is None:
            baseline = work / "baseline"
            baseline.mkdir()
            with tarfile.open(args.baseline_archive) as archive:
                archive.extractall(baseline, filter="data")
        current = work / "candidate"
        shutil.copytree(REPO / "src", current / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        results = []
        measured = (("A", "FX08", baseline), ("D", "FX08", current), ("Oracle", "FX08", current),
                    ("B", "FX01", current), ("C", "FX01", current), ("D", "FX01", current))
        for arm, scenario, source in measured:
            target = work / f"{scenario}-{arm}"
            target.mkdir()
            output = target / "result.json"
            command = [sys.executable, str(Path(__file__).resolve()), "--worker", arm, "--scenario", scenario,
                       "--source-root", str(source.resolve()), "--work-dir", str(target),
                       "--worker-output", str(output), "--fixture-file", str(args.fixture_file.resolve()),
                       "--config-file", str(args.config_file.resolve())]
            completed = subprocess.run(command, cwd=target, env=isolated_environment(), capture_output=True,
                                       text=True, timeout=180, check=False)
            if completed.returncode:
                raise RuntimeError(f"comparison arm {scenario}/{arm} failed: {completed.stderr[-3500:]}")
            result = json.loads(output.read_text())
            (score if scenario == "FX08" else score_qa)(result, fixtures[scenario])
            results.append(result)
        report = {
            "kind": "offline_refactor_engineering_comparison", "created_at_utc": datetime.now(UTC).isoformat(),
            "validation_layer": "L2", "real_model_status": "not_run", "model_quality_claim": False,
            "model": "same source-regex-fx08-v1 within FX08; same source-aspects-fx01-v1 within FX01; reviewers shared within each diagnostic",
            "frozen_inputs": {"fixtures_sha256": sha256(args.fixture_file.read_bytes()),
                              "configuration_sha256": sha256(args.config_file.read_bytes()),
                              "comparison_script_sha256": sha256(Path(__file__).read_bytes()),
                              "baseline_source_sha256": source_hashes(baseline),
                              "candidate_source_sha256": source_hashes(current)},
            "arms": results,
            "diagnostic_design": {
                "FX08": "A frozen baseline versus D complete path and Oracle supplied source sentences; same source-only action parser",
                "FX01": "B read-only diagnostic suppresses precheck/supplement; C/D use identical complete production QA safety path with controlled source retrieval",
                "B_is_production_configuration": False,
                "C_and_D_separately_isolate_M4": False,
                "safety_constraints_disabled": False,
                "causal_scope": "FX01 isolates the availability of one bounded supplementary retrieval under a controlled first-round evidence gap; it does not estimate a separate M4 contribution",
            },
            "additional_fixture_status": [{"fixture_id": identifier, "execution_status": "not_run",
                "reason": "semantic fixture acceptance is reported separately; this comparison only scripts FX08 confirmations and FX01 source aspects",
                "source_sha256": sha256(fixtures[identifier]["source_text"].encode())}
                for identifier in ("FX03", "FX06", "FX07")],
            "not_measured": {"review_false_accept_reject": "not_run: no labeled correct/incorrect draft experiment",
                             "clarification_abstention_quality": "partial: FX01 controlled evidence gap stops B safely; no general false-refusal rate measured",
                             "failure_recovery_rate": "reported by acceptance suite; no fault injected here",
                             "cross_run_dedup_rate": "reported by acceptance suite; this diagnostic checks repeated approval only"},
            "limitations": ["Synthetic fixtures were authored in the supplied plan and have no independent human review here.",
                "Scripted passes measure data delivery and engineering contracts, not real-model comprehension or generalization.",
                "The legacy schema cannot represent condition/status/provenance fields; absent fields are unknown, not correct.",
                "Oracle supplies source-selected explicit action sentences to the same parser/reviewer and full current safety path; it is not an independent human-annotated oracle.",
                "B's no-supplement subclass exists only inside this QA diagnostic script; it is not a production setting or a safety-validator ablation.",
                "C and D retain the identical production safety path on FX01, so this experiment does not isolate an M4 effect; FX03/06/07 comparisons remain not_run.",
                "Approval and tasks are confined to freshly created synthetic temporary SQLite databases."],
            "reproduce": ".venv/bin/python scripts/refactor_comparison.py --output reports/refactor/comparison.json",
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"output": str(args.output), "arms": [{"arm": result["arm"], "fixture_id": result["fixture_id"],
            "precision": result["metrics"]["precision"], "recall": result["metrics"]["recall"],
            "required_fact_recall": result["metrics"].get("required_fact_recall"),
            "coverage": result["coverage"], "approval": result["approval"]} for result in results]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
