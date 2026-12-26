"""Counterbalanced Jev experiments; labels never enter inference payloads.

Frozen review isolates the reviewer on identical drafts. End-to-end experiments
measure the production workflow, including repairs and failures, using a fixed
retrieval configuration. Neither synthetic labels nor automatic contract checks
establish that the system should adopt Jev.
"""

import copy
import fcntl
import hashlib
import json
import math
import random
import re
import statistics
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from meeting_agent.agent_evaluation import _configuration, canonical_sha256, load_dataset
from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.model_evaluation import check_case
from meeting_agent.provider import FakeModel, make_model
from meeting_agent.review_anchors import validate_review_anchors
from meeting_agent.schemas import (
    AnchoredCoverageReview,
    Chunk,
    CoverageReview,
    Draft,
    MeetingInput,
    ModelCoverageReview,
    ResponseInfo,
    RunRequest,
)
from meeting_agent.storage import Store
from meeting_agent.validation import validate_draft
from meeting_agent.workflow import Workflow

ARMS = ("off", "shadow", "cascade")
REVIEW_PAYLOAD_KEYS = {
    "question", "mode", "aspects", "evidence", "draft", "response", "review_contract",
    "request_context",
}


def _now():
    return datetime.now(UTC).isoformat()


def _save(path, report):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def load_review_dataset(path):
    raw = Path(path).read_bytes()
    dataset = json.loads(raw)
    if (dataset.get("schema_version") != 1 or not dataset.get("dataset_id")
            or not isinstance(dataset.get("cases"), list) or not dataset["cases"]):
        raise ValueError("Expected a nonempty version 1 frozen-review dataset")
    seen = set()
    for case in dataset["cases"]:
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or not case_id or case_id in seen:
            raise ValueError("Review case IDs must be nonempty and unique")
        seen.add(case_id)
        if case.get("visibility") not in {"synthetic", "public"}:
            raise ValueError("Review cases must be explicitly public or synthetic")
        if not isinstance(case.get("expected_accept"), bool):
            raise ValueError("Each review case requires a boolean expected_accept label")
        payload = case.get("payload")
        if not isinstance(payload, dict) or set(payload) - REVIEW_PAYLOAD_KEYS:
            raise ValueError("Review payload contains unsupported fields, possibly labels")
        if (not isinstance(payload.get("question"), str) or not payload["question"].strip()
                or payload.get("mode") not in {"qa", "actions"}):
            raise ValueError("Review payload requires a question and qa/actions mode")
        if payload.get("review_contract") not in {"issues-v1", "anchored-issues-v2"}:
            raise ValueError("Use the explicit production review contract")
        Draft.model_validate(payload.get("draft"))
        evidence = payload.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise ValueError("Frozen review requires nonempty evidence")
        chunks = [Chunk.model_validate(chunk) for chunk in evidence]
        if len({chunk.chunk_id for chunk in chunks}) != len(chunks):
            raise ValueError("Review evidence chunk IDs must be unique")
        if payload.get("response") is not None:
            ResponseInfo.model_validate(payload["response"])
        errors = validate_draft(payload["draft"], evidence, mode=payload["mode"],
                                response_kind=(payload.get("response") or {}).get("kind"))
        if errors:
            raise ValueError("Frozen reviews must pass the deterministic checks preceding review")
    return dataset, hashlib.sha256(raw).hexdigest()


def review_accepts(output, payload):
    """Match Workflow._review, including issue/anchor validation and abstention."""
    contract = payload.get("review_contract")
    schema = (AnchoredCoverageReview if contract == "anchored-issues-v2"
              else ModelCoverageReview if contract == "issues-v1" else CoverageReview)
    parsed = schema.model_validate(output).model_dump(mode="json")
    if contract == "anchored-issues-v2":
        validate_review_anchors(parsed, payload)
    for issue in parsed.get("issues", []):
        for field, group in (("claim_index", "answer"), ("action_index", "actions")):
            index = issue.get(field)
            if index is not None and index >= len(payload["draft"].get(group, [])):
                raise ValueError("Review issue index is outside draft")
    return not parsed.get("issues") and (
        (parsed["assessment"] == "complete" and not parsed["missing_aspects"])
        or (parsed["assessment"] == "insufficient" and payload["draft"]["insufficient_evidence"]))


def _number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def safe_usage(usage):
    """Metrics allowlist: never persist settings, credentials, prompts or raw errors."""
    if not isinstance(usage, dict):
        return {"unknown_usage": True}
    safe = {key: usage[key] for key in (
        "input_tokens", "output_tokens", "requests", "latency_ms", "cost_usd",
        "schema_retries", "transport_retries", "truncation_retries",
        "known_input_tokens", "known_output_tokens", "known_cost_usd", "retries", "checks",
    ) if _number(usage.get(key))}
    safe["cost_usd"] = safe.get("cost_usd")
    safe["unknown_usage"] = bool(usage.get("unknown_usage", False)) or any(
        key not in safe for key in ("input_tokens", "output_tokens", "requests"))
    for field, total in (("known_input_tokens", "input_tokens"),
                         ("known_output_tokens", "output_tokens"), ("known_cost_usd", "cost_usd")):
        safe[field] = safe.get(field, safe.get(total) or 0)
    safe["cost_known"] = safe["cost_usd"] is not None
    for key in ("provider", "model", "requested_model", "stage"):
        if isinstance(usage.get(key), str):
            safe[key] = usage[key][:200]
    if usage.get("jev_mode") in ARMS:
        safe["jev_mode"] = usage["jev_mode"]
    if usage.get("jev_outcome") in {"pass", "refer", "skipped", "error"}:
        safe["jev_outcome"] = usage["jev_outcome"]
    if usage.get("outcome") in {"pass", "refer", "skipped", "error"}:
        safe["outcome"] = usage["outcome"]
    if isinstance(usage.get("fallback"), bool):
        safe["fallback"] = usage["fallback"]
    if _number(usage.get("min_probability")):
        safe["min_probability"] = usage["min_probability"]
    if isinstance(usage.get("error_code"), str) and re.fullmatch(r"[A-Z_]{3,80}", usage["error_code"]):
        safe["error_code"] = usage["error_code"]
    safe["jev_fallback"] = usage.get("jev_fallback") is True
    for key in ("decision_usage", "generation_usage"):
        if isinstance(usage.get(key), dict):
            safe[key] = safe_usage({k: v for k, v in usage[key].items()
                                    if k not in {"decision_usage", "generation_usage"}})
    components = [safe[key] for key in ("decision_usage", "generation_usage") if key in safe]
    if components:
        for field in ("known_input_tokens", "known_output_tokens", "known_cost_usd"):
            if not _number(usage.get(field)):
                safe[field] = sum(component[field] for component in components)
    if isinstance(usage.get("checks"), dict):
        safe["checks"] = {str(key)[:80]: value for key, value in usage["checks"].items()
                          if _number(value) and value <= 1}
    return safe


def _sum_usage(parts):
    """Top-level totals already contain nested components: do not double count."""
    values = [safe_usage(part) for part in parts]
    unknown = not values or any(v["unknown_usage"] for v in values)
    total = {key: sum(v.get(key, 0) for v in values) for key in
             ("requests", "schema_retries", "transport_retries", "known_input_tokens",
              "known_output_tokens", "known_cost_usd")}
    for key in ("input_tokens", "output_tokens"):
        total[key] = None if unknown else sum(v[key] for v in values)
    total["unknown_usage"] = unknown
    total["cost_usd"] = (sum(v["cost_usd"] for v in values)
                         if values and all(v["cost_usd"] is not None for v in values) else None)
    total["jev_fallback"] = any(v["jev_fallback"] for v in values)
    total["jev_outcomes"] = {outcome: sum(v.get("jev_outcome") == outcome for v in values)
                             for outcome in ("pass", "refer", "skipped", "error")}
    total["calls"] = values
    return total


def _estimate_cost(usage, pricing):
    """Flat generation-rate estimate plus observed Jev bill; never actual billing."""
    estimates = []
    for call in usage.get("calls", []):
        wrapped = call.get("jev_mode") in {"shadow", "cascade"} or "decision_usage" in call
        generation = call.get("generation_usage") if wrapped else call
        decision = call.get("decision_usage") if wrapped else None
        generation_cost = None
        if pricing is not None:
            if generation is None:
                generation_cost = 0.0
            elif not generation.get("unknown_usage", True):
                generation_cost = (generation["input_tokens"] * pricing["input_usd_per_million"]
                                   + generation["output_tokens"] * pricing["output_usd_per_million"]) / 1_000_000
        decision_cost = decision.get("cost_usd") if decision is not None else 0.0
        estimate = (generation_cost + decision_cost
                    if generation_cost is not None and decision_cost is not None else None)
        call["estimated_generation_cost_usd"] = generation_cost
        call["estimated_cost_usd"] = estimate
        estimates.append(estimate)
    usage["estimated_cost_usd"] = (sum(estimates) if estimates and all(value is not None for value in estimates) else None)


def _stats(values):
    values = sorted(float(v) for v in values if isinstance(v, (int, float)) and math.isfinite(v))
    if not values:
        return {"n": 0, "mean": None, "p50": None, "p95": None}

    def percentile(p):
        index = (len(values) - 1) * p
        lo, hi = math.floor(index), math.ceil(index)
        return round(values[lo] + (values[hi] - values[lo]) * (index - lo), 4)

    return {"n": len(values), "mean": round(statistics.mean(values), 4),
            "p50": percentile(.5), "p95": percentile(.95)}


def _paired_interval(pairs, metric, seed=0):
    """Bootstrap cases, keeping repetitions together; not independent-call CIs."""
    groups = {}
    for base, candidate in pairs:
        a, b = metric(base), metric(candidate)
        if a is not None and b is not None:
            groups.setdefault(base.get("cluster_id", base["case_id"]), []).append(b - a)
    values = [statistics.mean(items) for items in groups.values()]
    if len(values) < 2:
        return {"case_clusters": len(values), "mean_delta": statistics.mean(values) if values else None,
                "ci95": None}
    rng = random.Random(seed)
    estimates = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(2000))
    return {"case_clusters": len(values), "mean_delta": round(statistics.mean(values), 6),
            "ci95": [round(estimates[49], 6), round(estimates[1949], 6)]}


def summarize(report):
    rows, plan = report["rows"], report["planned_trials"]
    fixture = report["configuration"]["fixture"]
    review_suite = report["suite"] == "review"
    summary = {"planned_trials": len(plan), "recorded_trials": len(rows),
               "unrun_trials": len(plan) - len(rows), "arms": {}, "paired": {},
               "adoption_conclusion": "insufficient_evidence",
               "semantic_review_status": "fixture_only" if fixture else (
                   "synthetic_labels_require_independent_review" if review_suite
                   and not report["dataset_provenance"].get("human_verified")
                   else "pending_independent_review"),
               "quality_scope": "frozen-review label agreement" if review_suite else "automatic workflow contracts only"}
    for arm in report["configuration"]["arms"]:
        selected = [r for r in rows if r["arm"] == arm]
        planned = [r for r in plan if r["arm"] == arm]
        usage = [r.get("usage") or {} for r in selected]
        calls = [call for value in usage for call in value.get("calls", [])]
        decision_calls = [call["decision_usage"] for call in calls if "decision_usage" in call]
        generation_calls = [call["generation_usage"] for call in calls if "generation_usage" in call]
        generation_calls += [call for call in calls if "generation_usage" not in call
                             and "decision_usage" not in call
                             and call.get("jev_mode") not in {"shadow", "cascade"}]
        costs = [value.get("cost_usd") for value in usage]
        estimates = [value.get("estimated_cost_usd") for value in usage]
        arm_summary = {
            "planned": len(planned), "recorded": len(selected),
            "returned": sum(r["status"] == "returned" for r in selected),
            "errors": sum(r["status"] != "returned" for r in selected),
            "unrun": len(planned) - len(selected),
            "latency_ms_all_attempts": None if fixture else _stats(r.get("latency_ms") for r in selected),
            "latency_ms_returned": None if fixture else _stats(r.get("latency_ms") for r in selected if r["status"] == "returned"),
            "known_requests": sum(value.get("requests", 0) for value in usage),
            "known_generation_requests": sum(call.get("requests", 0) for call in generation_calls),
            "known_decision_requests": sum(call.get("requests", 0) for call in decision_calls),
            "review_latency_ms": None if fixture else _stats(call.get("latency_ms") for call in calls if call.get("stage") == "review"),
            "decision_latency_ms": None if fixture else _stats(call.get("latency_ms") for call in decision_calls),
            "known_input_tokens": sum(value.get("known_input_tokens", 0) for value in usage),
            "known_output_tokens": sum(value.get("known_output_tokens", 0) for value in usage),
            "unknown_usage_trials": sum(value.get("unknown_usage", True) for value in usage),
            "actual_cost_usd": (sum(costs) if not fixture and len(selected) == len(planned)
                                and costs and all(value is not None for value in costs) else None),
            "known_cost_subtotal_usd": None if fixture else sum(value.get("known_cost_usd", 0) for value in usage),
            "unknown_cost_trials": sum(value is None for value in costs),
            "estimated_cost_usd": (sum(estimates) if not fixture and len(selected) == len(planned)
                                   and estimates and all(value is not None for value in estimates) else None),
            "unknown_estimated_cost_trials": sum(value is None for value in estimates),
            "decision_known_cost_subtotal_usd": None if fixture else sum(call.get("known_cost_usd", 0) for call in decision_calls),
            "decision_unknown_cost_calls": sum(call.get("cost_usd") is None for call in decision_calls),
            "fallback_trials": sum(value.get("jev_fallback", False) for value in usage),
            "decision_outcomes": {key: sum(value.get("jev_outcomes", {}).get(key, 0) for value in usage)
                                  for key in ("pass", "refer", "skipped", "error")},
            "correct_or_contract_passed_planned_rate": None if fixture else sum(r.get("correct") is True for r in selected) / len(planned),
            "repair_count": sum(r.get("repair_count", 0) for r in selected),
            "retrieval_fallback_trials": sum(r.get("retrieval_fallback", False) for r in selected),
        }
        if review_suite:
            positive = [r for r in selected if r.get("expected_accept") is True]
            negative = [r for r in selected if r.get("expected_accept") is False]
            observed_positive = [r for r in positive if r.get("accepted") is not None]
            observed_negative = [r for r in negative if r.get("accepted") is not None]
            arm_summary["review_labels"] = None if fixture else {
                "false_accepts": sum(r.get("accepted") is True for r in negative),
                "false_rejects": sum(r.get("accepted") is False for r in positive),
                "observed_should_reject": len(observed_negative),
                "observed_should_accept": len(observed_positive),
                "false_accept_rate_on_returned": (sum(r["accepted"] for r in observed_negative) / len(observed_negative)
                                                  if observed_negative else None),
                "false_reject_rate_on_returned": (sum(not r["accepted"] for r in observed_positive) / len(observed_positive)
                                                  if observed_positive else None),
                "unknown_decisions": sum(r.get("accepted") is None for r in selected),
            }
        summary["arms"][arm] = arm_summary
    indexed = {(r["case_id"], r["repetition"], r["arm"]): r for r in rows}
    for arm in report["configuration"]["arms"]:
        if arm == "off":
            continue
        pairs = [(r, indexed[(r["case_id"], r["repetition"], arm)]) for r in rows
                 if r["arm"] == "off" and (r["case_id"], r["repetition"], arm) in indexed]
        summary["paired"][arm + "_minus_off"] = {"recorded_pairs": len(pairs),
            "both_returned": sum(a["status"] == b["status"] == "returned" for a, b in pairs),
            "discordance": None if fixture else {
                "both_correct": sum(a.get("correct") is True and b.get("correct") is True for a, b in pairs),
                "off_only_correct": sum(a.get("correct") is True and b.get("correct") is not True for a, b in pairs),
                "candidate_only_correct": sum(a.get("correct") is not True and b.get("correct") is True for a, b in pairs),
                "neither_correct": sum(a.get("correct") is not True and b.get("correct") is not True for a, b in pairs),
            },
            "correctness_delta": None if fixture else _paired_interval(pairs, lambda r: int(r.get("correct") is True)),
            "latency_delta_ms": None if fixture else _paired_interval(pairs, lambda r: r.get("latency_ms")),
            "latency_delta_ms_both_returned": None if fixture else _paired_interval(
                [(a, b) for a, b in pairs if a["status"] == b["status"] == "returned"], lambda r: r.get("latency_ms")),
            "cost_delta_usd": None if fixture else _paired_interval(pairs, lambda r: (r.get("usage") or {}).get("cost_usd")),
            "estimated_cost_delta_usd": None if fixture else _paired_interval(pairs, lambda r: (r.get("usage") or {}).get("estimated_cost_usd")),
            "input_token_delta": None if fixture else _paired_interval(pairs, lambda r: None if (r.get("usage") or {}).get("unknown_usage", True) else r["usage"]["input_tokens"]),
            "output_token_delta": None if fixture else _paired_interval(pairs, lambda r: None if (r.get("usage") or {}).get("unknown_usage", True) else r["usage"]["output_tokens"]),
        }
    return summary


def _trial_plan(cases, arms, repetitions, seed):
    """Randomized blocks and rotated arm order balance temporal/provider effects."""
    rng, plan = random.Random(seed), []
    cases = list(cases)
    rng.shuffle(cases)
    initial = list(arms)
    rng.shuffle(initial)
    for repetition in range(1, repetitions + 1):
        for index, case in enumerate(cases):
            offset = (index + repetition - 1) % len(initial)
            order = initial[offset:] + initial[:offset]
            for position, arm in enumerate(order):
                plan.append({"trial_id": canonical_sha256([case["case_id"], repetition, arm])[:24],
                             "case_id": case["case_id"], "repetition": repetition,
                             "arm": arm, "position_in_block": position})
    return plan


def _source_hashes():
    sources = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
               for path in sorted(Path(__file__).parent.glob("*.py"))}
    script = Path(__file__).parents[2] / "scripts" / "evaluate_jev.py"
    if script.exists():
        sources["scripts/evaluate_jev.py"] = hashlib.sha256(script.read_bytes()).hexdigest()
    for name in ("pyproject.toml", "uv.lock"):
        dependency = Path(__file__).parents[2] / name
        if dependency.exists():
            sources[name] = hashlib.sha256(dependency.read_bytes()).hexdigest()
    return sources


def _config(settings, arms, repetitions, seed, fixture, suite, selected_ids, stop_after_failures):
    config = _configuration(settings, [settings.retrieval_mode], fake=fixture,
                             repetitions=repetitions, split="all", case_ids=selected_ids, order_seed=seed)
    config.update({"arms": list(arms), "fixture": fixture, "suite": suite,
                   "fixture_retrieval": "network-free legacy lexical" if fixture and suite == "end-to-end" else None,
                   "stop_after_failures": stop_after_failures,
                   "jev": {name: getattr(settings, name, None) for name in (
                       "jev_model", "jev_accept_threshold", "jev_timeout_seconds", "jev_max_state_chars")}})
    return config


class _FixtureReview:
    """Constant output exercises report plumbing without using labels or a service."""

    def complete(self, stage, payload):
        assert stage == "review"
        return {"assessment": "complete", "missing_aspects": [], "rationale": "离线固定响应。", "issues": []}, {
            "provider": "fixture", "requests": 0, "input_tokens": 0, "output_tokens": 0,
            "unknown_usage": False, "cost_usd": None,
        }


def _failure(exc):
    code = getattr(exc, "code", None)
    return {"code": code if isinstance(code, str) and re.fullmatch(r"[A-Z_]{3,80}", code)
            else "EVALUATION_ATTEMPT_FAILED", "error_class": type(exc).__name__}


class _ReviewRunner:
    def __init__(self, cases, settings, arms, fixture, factory):
        self.cases = {case["case_id"]: case for case in cases}
        self.models = {arm: factory(settings.model_copy(update={"jev_mode": arm}))
                       if factory else _FixtureReview() if fixture
                       else make_model(settings.model_copy(update={"jev_mode": arm})) for arm in arms}

    def run(self, item):
        case = self.cases[item["case_id"]]
        payload = copy.deepcopy(case["payload"])
        started = time.monotonic()
        usage = None
        try:
            output, usage = self.models[item["arm"]].complete("review", payload)
            accepted = review_accepts(output, case["payload"])
            result = {"status": "returned", "accepted": accepted, "review": output,
                      "correct": accepted == case["expected_accept"], "error": None}
        except Exception as exc:
            usage = getattr(exc, "usage", usage)
            result = {"status": "failed", "accepted": None, "review": None,
                      "correct": False, "error": _failure(exc)}
        return {**item, **result, "expected_accept": case["expected_accept"],
                "cluster_id": case.get("group_id") or case["case_id"],
                "payload_sha256": canonical_sha256(case["payload"]),
                "latency_ms": round((time.monotonic() - started) * 1000, 3),
                "usage": _sum_usage([usage]), "completed_at": _now()}


class _WorkflowRunner:
    def __init__(self, stack, dataset, cases, settings, arms, fixture, factory, runtime, identity, dataset_sha, retriever_factory):
        self.cases = {case["case_id"]: case for case in cases}
        self.workspace = "jev-eval-" + identity
        self.store = Store(runtime / "business.db")
        stack.callback(self.store.close)
        meetings = {m["meeting_id"]: m for m in dataset["meetings"]}
        self.cluster_ids = {mid: meeting.get("group_id") or mid for mid, meeting in meetings.items()}
        self.meeting_ids = {}
        for source_id in dict.fromkeys(case["meeting_id"] for case in cases):
            meeting = meetings[source_id]
            saved, _ = self.store.import_meeting(self.workspace, dataset_sha + ":" + source_id,
                MeetingInput.model_validate({key: meeting.get(key) for key in ("title", "meeting_date", "transcript")}))
            self.meeting_ids[source_id] = saved["meeting_id"]
        self.flows, self.retrievers, self.indexed = {}, {}, set()
        self.retrieval_mode = "bm25" if fixture and retriever_factory is None else settings.retrieval_mode
        for arm in arms:
            cfg = settings.model_copy(update={"jev_mode": arm, "data_dir": runtime})
            model = factory(cfg) if factory else FakeModel() if fixture else make_model(cfg)
            retriever = (None if fixture and retriever_factory is None
                         else (retriever_factory or RetrievalService)(cfg))
            if retriever is not None:
                stack.callback(retriever.close)
            flow = Workflow(self.store, model, runtime / f"checkpoints-{arm}.db",
                            max_context_chars=cfg.max_context_chars, retriever=retriever)
            stack.callback(flow.close)
            self.flows[arm], self.retrievers[arm] = flow, retriever

    def run(self, item):
        case, arm = self.cases[item["case_id"]], item["arm"]
        meeting_id = self.meeting_ids[case["meeting_id"]]
        started = time.monotonic()
        workflow_started = None
        events, preparation = [], None
        try:
            if self.retrieval_mode != "bm25" and (arm, meeting_id) not in self.indexed:
                preparation = self.retrievers[arm].index_meeting(
                    self.workspace, meeting_id, self.store.get_chunks(self.workspace, meeting_id))
                self.indexed.add((arm, meeting_id))
            workflow_started = time.monotonic()
            run = self.flows[arm].start(self.workspace, RunRequest(meeting_id=meeting_id,
                question=case["question"], mode=case.get("mode", "qa"), idempotency_key=item["trial_id"]))
            if run["status"] == "running":
                run = self.flows[arm].retry(self.workspace, run["run_id"])
            events = self.store.list_events(self.workspace, run["run_id"])
        except Exception as exc:
            run = {"status": "failed", "result": None, "error": _failure(exc)}
        result = run.get("result") or {}
        # Include failed calls from events, not only successful usage in final state.
        usage = [event["data"] for event in events if event["event"] == "model.usage"]
        audit = check_case(case, run, len(self.store.list_tasks(self.workspace)))
        diagnostics = result.get("retrieval_diagnostics") or {}
        finished = time.monotonic()
        return {**item, "status": "failed" if run["status"] == "failed" else "returned",
                "cluster_id": self.cluster_ids[case["meeting_id"]],
                "workflow_status": run["status"], "correct": audit["automatic_passed"],
                "error": run.get("error"), "run_id": run.get("run_id"),
                "result": result, "expected": case["expected"], "audit": audit,
                "latency_ms": round((finished - (workflow_started or started)) * 1000, 3),
                "total_latency_ms": round((finished - started) * 1000, 3),
                "index_preparation_ms": round(((workflow_started or finished) - started) * 1000, 3),
                "index_preparation": preparation,
                "repair_count": result.get("repair_count", 0),
                "retrieval_fallback": diagnostics.get("fallback", False),
                "actual_retrieval_mode": diagnostics.get("actual_mode"),
                "evidence_sha256": canonical_sha256(result.get("evidence", [])),
                "usage": _sum_usage(usage), "completed_at": _now()}


def run_jev_evaluation(dataset_path, output, settings: Settings, *, suite="review",
                       arms=("off", "cascade"), repetitions=2, order_seed=0, max_cases=100,
                       max_runs=400, case_ids=None, resume=False, fixture=False, plan_only=False,
                       stop_after_failures=4, runtime_dir=None, model_factory=None,
                       retriever_factory=None, progress=print,
                       generation_input_usd_per_million=None, generation_output_usd_per_million=None):
    """Run bounded trials, atomically checkpointing both errors and successes.

    A crash during a paid call is recorded as interrupted on resume rather than
    silently repeated. Start a new report to rerun it. No proposal is approved.
    """
    path = Path(output).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(path.suffix + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _run(dataset_path, path, settings, suite=suite, arms=arms,
                    repetitions=repetitions, order_seed=order_seed, max_cases=max_cases,
                    max_runs=max_runs, case_ids=case_ids or [], resume=resume, fixture=fixture,
                    plan_only=plan_only, stop_after_failures=stop_after_failures,
                    runtime_dir=runtime_dir, model_factory=model_factory,
                    retriever_factory=retriever_factory, progress=progress,
                    generation_input_usd_per_million=generation_input_usd_per_million,
                    generation_output_usd_per_million=generation_output_usd_per_million)


def _run(dataset_path, path, settings, *, suite, arms, repetitions, order_seed, max_cases,
         max_runs, case_ids, resume, fixture, plan_only, stop_after_failures, runtime_dir,
         model_factory, retriever_factory, progress,
         generation_input_usd_per_million, generation_output_usd_per_million):
    arms = list(arms)
    if suite not in {"review", "end-to-end"}:
        raise ValueError("Suite must be review or end-to-end")
    if not arms or "off" not in arms or len(set(arms)) != len(arms) or any(a not in ARMS for a in arms) or len(arms) < 2:
        raise ValueError("Select unique arms including off and shadow/cascade")
    if not 1 <= repetitions <= 20 or not 1 <= max_cases <= 1000 or not 1 <= max_runs <= 4000 or stop_after_failures < 1:
        raise ValueError("Invalid bounded trial settings")
    dataset, dataset_sha = (load_review_dataset(dataset_path) if suite == "review" else load_dataset(dataset_path))
    unknown = set(case_ids) - {case["case_id"] for case in dataset["cases"]}
    if unknown:
        raise ValueError("Unknown selected case IDs")
    cases = [case for case in dataset["cases"] if not case_ids or case["case_id"] in case_ids]
    if not cases or len(cases) > max_cases or len(cases) * len(arms) * repetitions > max_runs:
        raise ValueError("Selected matrix exceeds explicit case/run bounds or is empty")
    if not fixture and not plan_only and not model_factory:
        if not settings.is_real_provider:
            raise ValueError("A real generation provider is required; use --fixture for offline plumbing")
        if not settings.jev_api_key.get_secret_value():
            raise ValueError("JEV_OPENROUTER_API_KEY is required for live evaluation")
    configuration = _config(settings, arms, repetitions, order_seed, fixture, suite,
                            [case["case_id"] for case in cases], stop_after_failures)
    rates = [generation_input_usd_per_million, generation_output_usd_per_million]
    if any(value is not None for value in rates) and not all(_number(value) for value in rates):
        raise ValueError("Supply both nonnegative finite generation input/output prices, or neither")
    pricing = (None if rates == [None, None] else {"input_usd_per_million": rates[0],
               "output_usd_per_million": rates[1],
               "assumption": "User-supplied flat rates; no cached-token discount or provider tier adjustment; estimated only"})
    configuration["estimated_generation_pricing"] = pricing
    plan = _trial_plan(cases, arms, repetitions, order_seed)
    source_sha = _source_hashes()
    fingerprint = canonical_sha256(configuration)
    identity = hashlib.sha256(str(path).encode()).hexdigest()[:20]
    runtime = Path(runtime_dir or settings.data_dir / "jev-evaluation" / identity).resolve()
    binding = {"schema_version": 1, "kind": "jev_paired_evaluation", "suite": suite,
               "dataset_sha256": dataset_sha, "config_sha256": fingerprint,
               "configuration": configuration, "source_sha256": source_sha,
               "planned_trials": plan, "runtime_dir": str(runtime)}
    if path.exists():
        if not resume:
            raise ValueError("Refusing to overwrite a report; use --resume with identical frozen inputs")
        report = json.loads(path.read_text())
        if any(report.get(key) != value for key, value in binding.items()):
            raise ValueError("Resume requires identical source, dataset, configuration, plan and runtime")
        if report.get("rows_sha256") != canonical_sha256(report.get("rows", [])):
            raise ValueError("Recorded trial checksum mismatch")
        planned = {item["trial_id"]: item for item in plan}
        seen = set()
        for row in report["rows"]:
            if row.get("trial_id") in seen or row.get("trial_id") not in planned:
                raise ValueError("Invalid or duplicate recorded trial")
            if any(row.get(key) != value for key, value in planned[row["trial_id"]].items()):
                raise ValueError("Recorded trial differs from frozen plan")
            seen.add(row["trial_id"])
        if report.get("summary") != summarize(report):
            raise ValueError("Report summary differs from recorded trials")
        if report.get("complete"):
            if len(report["rows"]) != len(plan):
                raise ValueError("Complete report is missing trials")
            return report
        pending = report.pop("in_progress", None)
        if pending:
            if pending not in planned or pending in seen:
                raise ValueError("Invalid interrupted trial")
            case = next(case for case in cases if case["case_id"] == planned[pending]["case_id"])
            report["rows"].append({**planned[pending], "status": "interrupted", "correct": False,
                "accepted": None, "expected_accept": case.get("expected_accept"),
                "latency_ms": None, "usage": _sum_usage([]),
                "error": {"code": "INTERRUPTED_ATTEMPT_UNKNOWN_USAGE"}, "completed_at": _now()})
        if suite == "end-to-end" and report["rows"] and not (runtime / "business.db").exists():
            raise ValueError("Resume workflow runtime is missing")
    else:
        if resume:
            raise ValueError("Resume report does not exist")
        report = {**binding, "dataset_id": dataset["dataset_id"], "created_at": _now(),
                  "dataset_provenance": {key: dataset.get(key) for key in (
                      "annotation_provenance", "annotation_status", "human_verified", "description")},
                  "rows": [], "sessions": [], "complete": False,
                  "limitations": [
                      "Fixture mode suppresses quality, latency and monetary comparisons; it is only a wiring smoke test.",
                      "Synthetic machine-authored labels are development data, not a held-out human benchmark.",
                      "Frozen-review arms receive exactly the same payload; expected labels are never sent to models.",
                      "End-to-end arms share retrieval configuration, not frozen generated plans or drafts; evidence hashes expose differences.",
                      "End-to-end quality requires independent blinded semantic review beyond automatic contract checks.",
                      "Latency includes retry/fallback time; end-to-end latency excludes separately recorded index preparation.",
                      "Unknown costs remain null; known subtotals and known tokens can undercount failed/unknown requests.",
                      "Errors and unrun trials remain in planned quality denominators; latency includes recorded failed attempts.",
                      "Confidence intervals bootstrap cases for review and meeting/group clusters for end-to-end; repetitions are not independent examples.",
                      "Optional flat generation prices yield estimates only, combined with known Jev billing; unknown token/billing attempts prevent total estimates.",
                      "No historical baseline is reused. Each arm is newly run in adjacent counterbalanced blocks.",
                      "An interrupted request may have incurred cost; resume records it as unknown and never silently retries it.",
                      "The runner never approves or executes an action proposal.",
                  ]}
    report["sessions"].append({"started_at": _now(), "resume": resume})
    report.pop("stop_reason", None)

    def save():
        report["summary"] = summarize(report)
        report["rows_sha256"] = canonical_sha256(report["rows"])
        _save(path, report)

    save()
    if plan_only:
        report["stop_reason"] = "plan_only"
        report["sessions"][-1]["finished_at"] = _now()
        save()
        return report
    recorded = {row["trial_id"] for row in report["rows"]}
    with ExitStack() as stack:
        if suite == "review":
            runner = _ReviewRunner(cases, settings, arms, fixture, model_factory)
        else:
            runtime.mkdir(parents=True, exist_ok=True)
            runner = _WorkflowRunner(stack, dataset, cases, settings, arms, fixture,
                model_factory, runtime, identity, dataset_sha, retriever_factory)
        failures = 0
        for item in plan:
            if item["trial_id"] in recorded:
                continue
            report["in_progress"] = item["trial_id"]
            save()
            row = runner.run(item)
            _estimate_cost(row["usage"], pricing)
            report["rows"].append(row)
            report.pop("in_progress", None)
            save()
            if progress:
                progress(json.dumps({"completed": len(report["rows"]), "planned": len(plan),
                    "case_id": item["case_id"], "arm": item["arm"], "status": row["status"]}, ensure_ascii=False))
            failures = failures + 1 if row["status"] != "returned" else 0
            if failures >= stop_after_failures:
                report["stop_reason"] = "consecutive_runtime_failures"
                break
    report["complete"] = len(report["rows"]) == len(plan)
    report["finished_at"] = _now()
    report["sessions"][-1]["finished_at"] = report["finished_at"]
    save()
    return report
