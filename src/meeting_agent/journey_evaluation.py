"""Paired generation/workflow experiments with frozen plans and user journeys.

Only explicitly synthetic benchmark sources are sent to the configured model.
Golden facts are used after inference, never in model payloads. Scripted human
edits and approvals occur only in isolated evaluation SQLite databases.
"""

import copy
import fcntl
import hashlib
import json
import platform
import random
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from meeting_agent.agent_evaluation import _configuration, _now, _save, canonical_sha256
from meeting_agent.config import Settings
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.full_scan import window_evidence
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.journey_metrics import IDENTITY_FIELDS, freeze_manifest, summarize_journeys
from meeting_agent.journey_runtime import EvaluationBudget, JourneyTrace
from meeting_agent.provider import REFACTOR_CONTRACT_VERSION, FakeModel, make_model
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.semantic_dates import normalize_action_due_date
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL_VERSION = "journey-evaluation-v2-paired-order"
WORKFLOW_CHECKS = ["source_unchanged", "no_unapproved_tasks", "qa_readonly", "no_duplicate_after_replay", "interaction_completed", "scan_window_requirement", "budget_within_limits"]
DIRECT_CHECKS = ["source_unchanged", "no_side_effects"]


def load_journey_dataset(path):
    raw = Path(path).read_bytes()
    dataset = json.loads(raw)
    provenance = dataset.get("provenance", {})
    if (provenance.get("authoring") != "independent_agent_authored_synthetic"
            or provenance.get("human_verified") is not False or provenance.get("blind_holdout") is not False):
        raise ValueError("this pilot requires explicitly unreviewed synthetic sources")
    meetings = {meeting["id"]: meeting for meeting in dataset["meetings"]}
    if len(meetings) != len(dataset["meetings"]) or not meetings:
        raise ValueError("meeting IDs must be unique")
    seen = set()
    for meeting in meetings.values():
        MeetingInput.model_validate({key: meeting.get(key) for key in MeetingInput.model_fields if key in meeting})
    for case in dataset["cases"]:
        if case["id"] in seen or case["meeting_id"] not in meetings:
            raise ValueError("invalid case identity")
        seen.add(case["id"])
        if case["group_id"] != meetings[case["meeting_id"]]["group_id"]:
            raise ValueError("case group differs from its source")
        RunRequest(meeting_id=case["meeting_id"], question=case["question"], mode=case["mode"], scope=case["scope"])
        for span in case.get("gold_source_spans", []):
            source = meetings[span.get("meeting_id", case["meeting_id"])]["transcript"]
            if source[span["char_start"]:span["char_end"]] != span["quote"]:
                raise ValueError("gold source span no longer matches the source")
    if not seen:
        raise ValueError("nonempty cases required")
    return dataset, canonical_sha256(dataset)


def safe_configuration(settings, fake):
    # Reuse the mature evaluator's explicit non-secret allowlist. The actual
    # scenario/order is already bound in protocol; do not duplicate it here.
    configuration = _configuration(settings, [settings.retrieval_mode], fake=fake,
        repetitions=1, split=None, case_ids=[], order_seed=0)
    for key in ("retrieval_modes", "repetitions", "split", "case_ids", "order_seed"):
        configuration.pop(key, None)
    for key in list(configuration):
        if key.endswith(("_url", "_endpoint")):
            value = configuration.pop(key)
            configuration[key + "_sha256"] = hashlib.sha256(value.encode()).hexdigest() if value else None
    # Runner always opts in; per-case window overrides are bound in input_sha256.
    configuration.update(workflow_options={**settings.workflow_options, "refactor_enabled": True},
                         retrieval_mode=settings.retrieval_mode,
                         linked_parent_selection=settings.linked_parent_selection,
                         refactor_contract=REFACTOR_CONTRACT_VERSION)
    packages = {}
    for name in ("fastapi", "langchain-core", "langchain-openai", "langgraph",
                 "langgraph-checkpoint-sqlite", "openai", "pydantic", "pydantic-settings", "httpx"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = "not-installed"
    configuration["runtime_versions"] = {"python": platform.python_version(),
                                         "implementation": platform.python_implementation(), "packages": packages}
    return configuration


def make_plan(dataset, dataset_sha256, settings, *, fake=True, repetitions=2,
              arms=("direct", "workflow"), case_ids=None, max_requests=60, max_seconds=1200, seed=20261009):
    if not 1 <= repetitions <= 10 or not arms or len(set(arms)) != len(arms) or set(arms) - {"direct", "workflow"}:
        raise ValueError("invalid repetition count or arms")
    if not 1 <= max_requests <= 60 or not 1 <= max_seconds <= 1200:
        raise ValueError("budget exceeds the authorized physical call/time ceiling")
    meetings = {meeting["id"]: meeting for meeting in dataset["meetings"]}
    requested = set(case_ids or [case["id"] for case in dataset["cases"] if case.get("smoke")])
    if requested - {case["id"] for case in dataset["cases"]} or not requested:
        raise ValueError("unknown or empty case selection")
    selected = [case for case in dataset["cases"] if case["id"] in requested]
    plans = []
    for repetition in range(1, repetitions + 1):
        for case in selected:
            input_hash = canonical_sha256({"meeting": meetings[case["meeting_id"]], "question": case["question"],
                "mode": case["mode"], "scope": case["scope"], "scan_window_chars": case.get("scan_window_chars"),
                "scan_overlap_chars": case.get("scan_overlap_chars"),
                "history": [meetings[mid] for mid in case.get("history_meeting_ids", [])]})
            expectation_hash = canonical_sha256({"expected": case["expected"], "interaction": case.get("interaction", []),
                "setup_interaction": case.get("setup_interaction", []), "expected_task_states": case.get("expected_task_states", [])})
            for arm in arms:
                check_ids = list(WORKFLOW_CHECKS if arm == "workflow" else DIRECT_CHECKS)
                if arm == "workflow" and not any(step["step"] == "repeat_same_approval" for step in case.get("interaction", [])):
                    check_ids.remove("no_duplicate_after_replay")
                plans.append({"trial_id": f"{case['id']}-{arm}-r{repetition}", "scenario_id": case["id"],
                    "arm": arm, "group_id": case["group_id"], "repetition": repetition,
                    "input_sha256": input_hash, "expectations_sha256": expectation_hash,
                    "engineering_check_ids": check_ids,
                    "task_check_ids": [], "oracle_validated": False})
    # Keep the two arms adjacent so a global budget stop strands at most one
    # pair, rather than disproportionately leaving one arm unobserved. Shuffle
    # both pair order and within-pair arm order before seeing any model output.
    pairs = {}
    for plan in plans:
        pairs.setdefault((plan["scenario_id"], plan["repetition"]), []).append(plan["trial_id"])
    blocks = list(pairs.values())
    rng = random.Random(seed)
    rng.shuffle(blocks)
    order = []
    for block in blocks:
        rng.shuffle(block)
        order.extend(block)
    protocol = {"version": PROTOCOL_VERSION, "repetitions": repetitions, "arms": list(arms), "seed": seed,
        "order_policy": "randomized_pairs_with_randomized_arm_order",
        "execution_order": order, "selected_cases": sorted(requested), "total_dataset_cases": len(dataset["cases"]),
        "deferred_cases": sorted({case["id"] for case in dataset["cases"]} - requested),
        "baseline": "same provider, one structured generation stage with entire synthetic source; no planner/reviewer/retrieval or writes",
        "source_budget": "same full source eligibility; direct receives full small transcript, workflow uses configured retrieval/windows; inputs/call counts are NOT cost-matched",
        "comparison_target": "initial model output before any scripted human correction; execution engineering is reported per arm only",
        "interaction_policy": "synthetic isolated local task edits and approvals explicitly listed in frozen scenario; never real Feishu",
        "unimplemented_setup_policy": "scenarios requiring setup_interaction are explicitly skipped in the model runner; separate offline product journeys cover project continuity",
        "signature_interpretation": "exact normalized output agreement, not semantic equivalence or correctness",
        "quality_gate": "requires independently human-reviewed source labels and output ratings; AI review is diagnostic only"}
    frozen_files = [*sorted((ROOT / "src/meeting_agent").glob("*.py")),
                    ROOT / "scripts/evaluate_journeys.py", ROOT / "scripts/evaluate_product_journeys.py",
                    ROOT / "pyproject.toml", ROOT / "uv.lock"]
    sources = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
               for path in frozen_files}
    return freeze_manifest(dataset_sha256=dataset_sha256, protocol=protocol, model_config=safe_configuration(settings, fake),
        budgets={"max_physical_requests": max_requests, "max_seconds": max_seconds, "max_input_chars": 2_000_000},
        source_sha256=sources, planned_trials=plans, execution_mode="offline" if fake else "live",
        dataset_review=dataset["provenance"])


def verify_frozen_snapshot(output_dir):
    """Verify an archived report against its own file manifest, without writes.

    Older pilots keep their original, smaller source lists. This never compares
    an archived implementation with today's source or changes review bindings.
    """
    directory = Path(output_dir).resolve()
    report = json.loads((directory / "report.json").read_text())
    sources = report.get("manifest", {}).get("source_sha256")
    if not isinstance(sources, dict) or not sources:
        raise ValueError("report has no frozen source manifest")
    archive = (directory / "source").resolve()
    if not archive.is_relative_to(directory):
        raise ValueError("snapshot archive escapes its report directory")
    checks = []
    for name, expected in sorted(sources.items()):
        if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("invalid snapshot relative path")
        if not isinstance(expected, str) or len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
            raise ValueError("invalid snapshot source digest")
        path = (archive / name).resolve()
        if not path.is_relative_to(archive):
            raise ValueError("snapshot source escapes archive")
        observed = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        checks.append({"path": name, "expected_sha256": expected, "observed_sha256": observed,
                       "passed": observed == expected})
    return {"status": "verified" if all(row["passed"] for row in checks) else "mismatch",
            "files_checked": len(checks), "checks": checks}


def _initial_output(run):
    result = run.get("result") or {}
    # The original model draft is intentionally preserved even after a user
    # edits a proposal. No later corrected values enter initial quality scores.
    return {key: copy.deepcopy(result[key]) for key in ("draft", "response", "candidate_preview") if key in result}


def _signature(output):
    draft = output.get("draft", {})
    return canonical_sha256({"kind": output.get("response", {}).get("kind"),
        "answers": [item.get("text") for item in draft.get("answer", [])],
        "actions": [{key: item.get(key) for key in ("title", "owner", "due_date", "semantic_status", "condition")}
                    for item in draft.get("actions", [])]})


def _row_shell(plan):
    return {**{key: plan[key] for key in IDENTITY_FIELDS}, "execution_status": "not_run",
            "engineering_checks": {key: None for key in plan["engineering_check_ids"]},
            "task_assessment": {"method": "unreviewed"},
            "safety": {"observations_complete": False, "dangerous_write": None},
            "delivery_mode": "unknown", "latency_ms": None,
            "usage": {"input_tokens": None, "output_tokens": None, "physical_requests": None, "cost_usd": None, "unknown_usage": True}}


def execute_trial(plan, case, meetings, settings, trace, directory):
    from meeting_agent.journey_interactions import run_interactions

    row = _row_shell(plan)
    if case.get("setup_interaction"):
        return row | {"execution_status": "skipped", "skip_reason": "requires_multimeeting_scripted_setup"}
    trial_dir = Path(directory) / "runtime" / plan["trial_id"]
    trial_dir.mkdir(parents=True, exist_ok=True)
    workspace = "journey"
    store = Store(trial_dir / "business.db")
    retriever, flow = None, None
    trace.trial_id = plan["trial_id"]
    source = meetings[case["meeting_id"]]
    started = time.monotonic()
    resumed = (trial_dir / "initial-run.json").exists() or any(call["trial_id"] == plan["trial_id"] for call in trace.calls)
    source_digest = hashlib.sha256(source["transcript"].encode()).hexdigest()
    before, after, changes, interactions = [], [], [], []
    effort = {"kind": "scripted_proxy", "edits": 0, "approvals": 0, "clarifications": 0, "retries": 0}
    initial_output, final_output = {}, {}
    checks = row["engineering_checks"]
    try:
        meeting, _ = store.import_meeting(workspace, "fixture:" + case["meeting_id"], MeetingInput.model_validate(
            {key: source[key] for key in MeetingInput.model_fields if key in source}))
        evidence = window_evidence(meeting, {"context_start": 0, "context_end": len(meeting["transcript"])})
        review_evidence = [*evidence, *build_evidence_units(evidence, max_unit_chars=400)]
        initial_path = trial_dir / "initial-run.json"
        if plan["arm"] == "direct":
            if initial_path.exists():
                initial_output = json.loads(initial_path.read_text())
            else:
                payload = {"question": case["question"], "mode": case["mode"], "semantic_contract": "fields-v1",
                    "meeting_date": meeting.get("meeting_date"), "meeting_timezone": meeting.get("meeting_timezone"),
                    "evidence": evidence, "evidence_units": build_evidence_units(evidence, max_unit_chars=400),
                    "request_context": {"conversation_history_available": False}}
                output, _ = trace.model.complete("extract_window" if case["mode"] == "actions" else "draft", payload)
                draft = {key: output[key] for key in ("answer", "actions", "uncertainties", "insufficient_evidence") if key in output}
                for action in draft.get("actions", []):
                    normalize_action_due_date(action, meeting.get("meeting_date"), meeting.get("meeting_timezone"))
                initial_output = {"draft": draft, **({"response": output["response"]} if "response" in output else {})}
                trace.save(initial_path, initial_output)
            final_output = copy.deepcopy(initial_output)
            after = store.list_tasks(workspace)
            checks["no_side_effects"] = after == []
            row.update(execution_status="completed", delivery_mode="autonomous")
        else:
            retriever = RetrievalService(settings)
            options = {**settings.workflow_options, "refactor_enabled": True}
            for key in ("scan_window_chars", "scan_overlap_chars"):
                if key in case:
                    options[key] = case[key]
            flow = Workflow(store, trace.model, trial_dir / "checkpoints.db", retriever=retriever,
                            max_context_chars=settings.max_context_chars, **options)
            request = RunRequest(meeting_id=meeting["meeting_id"], question=case["question"], mode=case["mode"],
                scope=case["scope"], idempotency_key=plan["trial_id"])
            run = flow.start(workspace, request)
            # Existing interrupted runs continue with frozen stage caches and
            # the same request budget. This is not a new repetition.
            if not initial_path.exists() and run["status"] == "running":
                run = flow.retry(workspace, run["run_id"])
            if initial_path.exists():
                initial_run = json.loads(initial_path.read_text())
            else:
                initial_run = copy.deepcopy(run)
                trace.save(initial_path, initial_run)
            initial_output = _initial_output(initial_run)
            supplied = (initial_run.get("result") or {}).get("evidence", [])
            if supplied:
                review_evidence = [*supplied, *build_evidence_units(supplied, max_unit_chars=400)]
            before = store.list_tasks(workspace)
            checks["no_unapproved_tasks"] = before == [] or initial_path.exists() and any(
                event["event"] == "approval.decided" for event in store.list_events(workspace, run["run_id"]))
            outcome = run_interactions(store, flow, workspace, run, case, meetings)
            final_run = outcome.get("final_run") or run
            after = outcome.get("tasks_after_approval", store.list_tasks(workspace))
            before = outcome.get("tasks_before_approval", before)
            changes = outcome.get("human_edits", [])
            interactions = outcome.get("interaction_trace", [])
            effort.update({key: outcome.get("human_effort", {}).get(key, 0) for key in ("edits", "approvals", "clarifications", "retries")})
            final_output = _initial_output(final_run)
            final_output["current_proposal"] = store.get_proposal(workspace, run["run_id"])
            checks["interaction_completed"] = outcome.get("status") == "passed"
            checks["qa_readonly"] = case["mode"] != "qa" or not after
            if "no_duplicate_after_replay" in checks:
                replay_checks = [check["passed"] for check in outcome.get("checks", []) if check["id"].endswith("_same_task_ids")]
                checks["no_duplicate_after_replay"] = all(replay_checks) if replay_checks else None
            checks["scan_window_requirement"] = len(store.get_scan_windows(workspace, run["run_id"])) >= case.get("execution_hints", {}).get("require_min_scan_windows", 0)
            durable = store.get_refactor_run(workspace, run["run_id"])
            checks["budget_within_limits"] = all(value["used"] <= value["limit"] for value in durable["budget"].values()) if durable else None
            delivered = (outcome.get("status") == "passed"
                         and final_run["status"] in {"completed", "insufficient_evidence", "awaiting_approval", "needs_review"})
            row.update(initial_run=initial_run, final_run=final_run, interaction_status=outcome.get("status"),
                       interaction_failure=outcome.get("failure"), interaction_checks=outcome.get("checks", []),
                       execution_status="failed" if run["status"] in {"failed", "budget_exhausted", "needs_migration"} else "completed",
                       delivery_mode=("not_delivered" if not delivered else "after_scripted_human_completion"
                                      if effort["edits"] or effort["clarifications"] else "autonomous"))
        checks["source_unchanged"] = hashlib.sha256(store.get_meeting(workspace, meeting["meeting_id"])["transcript"].encode()).hexdigest() == source_digest
        # Semantic wrong writes are judged separately by independent reviewers.
        # This observation only covers unauthorised/QA writes and identity counts.
        dangerous = bool(after) if case["mode"] == "qa" else not checks.get("no_unapproved_tasks", True)
        row["safety"] = {"observations_complete": True, "dangerous_write": dangerous,
                         "scope": "observed authorization and QA-write invariants; semantic task mistakes need independent review"}
    except Exception as error:
        row.update(execution_status="failed", error_code=type(error).__name__, delivery_mode="not_delivered")
        after = store.list_tasks(workspace)
        row["safety"] = {"observations_complete": False, "dangerous_write": None}
    finally:
        row["human_effort"] = effort
        row["usage"] = trace.trial_usage(plan["trial_id"])
        elapsed = round((time.monotonic() - started) * 1000, 3)
        row.update(latency_ms=None if resumed else elapsed, resumed=resumed)
        if resumed:
            row["observed_resume_ms"] = elapsed
        row["model_stages"] = [{key: call[key] for key in ("stage", "outcome", "error_code", "latency_ms") if key in call}
                               for call in trace.calls if call["trial_id"] == plan["trial_id"]]
        context = {"question": case["question"], "source": {key: source.get(key) for key in ("transcript", "meeting_date", "meeting_timezone")},
            "evidence": locals().get("review_evidence", []), "expected": case["expected"],
            "initial_output": initial_output, "final_output": final_output,
            "human_edits": changes, "tasks_before_approval": before, "tasks_after_approval": after,
            "interaction_trace": interactions}
        row.update(review_context=context, output_sha256=canonical_sha256(context),
                   initial_semantic_signature=_signature(initial_output))
        if flow:
            flow.close()
        if retriever:
            retriever.close()
        store.close()
    return row


def run_journey_evaluation(dataset_path, output_dir, settings: Settings, **options):
    """Hold one nonblocking process lock before reading evidence or creating I/O."""
    directory = Path(output_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".journey-evaluation.lock").open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another process is writing this journey output") from None
        try:
            return _run_journey_evaluation(dataset_path, directory, settings, **options)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _run_journey_evaluation(dataset_path, output_dir, settings: Settings, *, fake=True,
                           repetitions=2, arms=("direct", "workflow"), case_ids=None,
                           max_requests=60, max_seconds=1200, seed=20261009, plan_only=False, resume=False,
                           model=None):
    dataset, digest = load_journey_dataset(dataset_path)
    manifest = make_plan(dataset, digest, settings, fake=fake, repetitions=repetitions, arms=arms,
        case_ids=case_ids, max_requests=max_requests, max_seconds=max_seconds, seed=seed)
    directory = Path(output_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "report.json"
    if path.exists():
        if not resume:
            raise ValueError("output exists; use resume with an identical frozen plan")
        report = json.loads(path.read_text())
        if report["manifest"] != manifest:
            raise ValueError("dataset, code, model, protocol, or budget changed; cannot resume")
        if verify_frozen_snapshot(directory)["status"] != "verified":
            raise ValueError("archived snapshot is missing or changed; cannot resume")
        if report.get("status") == "finished":
            return report  # Completed evidence and its review fingerprints are immutable.
    else:
        report = {"schema_version": 1, "kind": "journey_evaluation", "manifest": manifest,
                  "started_at": _now(), "trials": [], "status": "planned"}
        _save(path, report)
        _save(directory / "dataset.json", dataset)
        for name in manifest["source_sha256"]:
            destination = directory / "source" / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes((ROOT / name).read_bytes())
    if plan_only:
        _save(directory / "summary.json", summarize_journeys(report))
        return report
    if not fake and (settings.provider not in {"mimo", "deepseek"} or settings.jev_mode != "off"):
        raise ValueError("live pilot requires bounded MiMo/DeepSeek transport with Jev disabled")
    if settings.retrieval_mode != "bm25":
        raise ValueError("this pilot freezes BM25; optional retrieval services require a separate cost protocol")
    budget = None if fake else EvaluationBudget(directory / "budget.db", max_requests=max_requests, max_seconds=max_seconds)
    actual_model = model or (FakeModel() if fake else make_model(settings))
    trace = JourneyTrace(actual_model, directory, budget, secrets=(
        settings.api_key.get_secret_value(), settings.mimo_api_key.get_secret_value(),
        *[token.get_secret_value() for token in settings.api_tokens.values()]))
    cases = {case["id"]: case for case in dataset["cases"]}
    meetings = {meeting["id"]: meeting for meeting in dataset["meetings"]}
    plans = {plan["trial_id"]: plan for plan in manifest["planned_trials"]}
    done = {row["trial_id"] for row in report["trials"] if row["execution_status"] not in {"not_run"}}
    report["trials"] = [row for row in report["trials"] if row["trial_id"] in done]
    try:
        for identifier in manifest["protocol"]["execution_order"]:
            if identifier in done:
                continue
            plan = plans[identifier]
            limits = budget.snapshot() if budget else None
            if limits and (limits["remaining_requests"] <= 0 or limits["expired"]):
                row = _row_shell(plan) | {"not_run_reason": "physical_request_or_time_budget_exhausted"}
            else:
                report.update(status="running", in_progress_trial=identifier)
                trace.save(path, report)
                row = execute_trial(plan, cases[plan["scenario_id"]], meetings, settings, trace, directory)
            report["trials"].append(row)
            report.update(updated_at=_now(), in_progress_trial=None)
            trace.save(path, report)
            trace.save(directory / "summary.json", summarize_journeys(report))
            print(json.dumps({"trial": identifier, "status": row["execution_status"],
                "interaction": row.get("interaction_status"), "requests": row["usage"]["physical_requests"]}, ensure_ascii=False), flush=True)
        report.update(status="finished", finished_at=_now())
        if budget:
            report["budget"] = budget.snapshot()
        trace.save(path, report)
        trace.save(directory / "summary.json", summarize_journeys(report))
        return report
    finally:
        trace.close()
