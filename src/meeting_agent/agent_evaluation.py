"""Resumable end-to-end evaluation through the actual production workflow.

Reference labels participate only in post-inference scoring. No task is approved.
"""

import fcntl
import hashlib
import json
import platform
import random
import re
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from meeting_agent.config import Settings
from meeting_agent.evaluation_dataset import validate_review_binding
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.model_evaluation import check_case
from meeting_agent.prompts import PROMPT_VERSION
from meeting_agent.provider import FakeModel, make_model
from meeting_agent.schemas import MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

MODES = ("bm25", "dense", "hybrid")
SOURCE_FILES = (
    "agent_evaluation.py", "evaluation_dataset.py", "model_evaluation.py", "provider.py", "prompts.py",
    "workflow.py", "retrieval.py", "hybrid_retrieval.py", "embeddings.py",
    "chunking.py", "parent_context.py", "metadata_filters.py",
    "evidence_packing.py", "query_retrieval.py", "topic_boundaries.py",
    "ami_topics.py", "vcsum_topics.py", "chunk_context.py", "chunk_profiles.py", "chunk_transforms.py",
    "semantic_chunking.py", "refined_semantic_chunking.py", "source_topic_chunking.py",
    "budget_parent_chunking.py",
    "local_dependencies.py", "dependency_returns.py",
    "budget_selection.py",
    "local_reranker.py", "model_reranking.py",
    "aspect_recall.py",
    "vector_index.py", "storage.py", "schemas.py", "validation.py", "config.py", "evidence_units.py",
    "evaluation_archive.py", "evaluation_review.py",
    "review_anchors.py", "model_transport.py", "codex_transport.py",
    "jev_review.py", "jev_client.py",
)


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _save(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _split(case: dict, meeting: dict) -> str:
    return str(case.get("benchmark_split") or case.get("split")
               or meeting.get("benchmark_split") or meeting.get("split") or "regression")


def load_dataset(path: str | Path) -> tuple[dict, str]:
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    validate_review_binding(data)
    if not isinstance(data.get("dataset_id"), str) or not data["dataset_id"]:
        raise ValueError("dataset_id is required")
    meetings, cases = data.get("meetings", []), data.get("cases", [])
    if not meetings or not cases:
        raise ValueError("nonempty meetings and cases are required")
    by_id = {m["meeting_id"]: m for m in meetings}
    if len(by_id) != len(meetings) or len({c["case_id"] for c in cases}) != len(cases):
        raise ValueError("Duplicate meeting/case IDs")
    for meeting in meetings:
        if meeting.get("visibility") not in {"public", "synthetic"}:
            raise ValueError("Only explicitly public/synthetic meetings may enter model evaluation")
        MeetingInput.model_validate({k: meeting.get(k) for k in ("title", "meeting_date", "transcript")})
    group_splits: dict[str, set[str]] = {}
    meeting_splits: dict[str, set[str]] = {}
    for case in cases:
        meeting = by_id.get(case["meeting_id"])
        if meeting is None:
            raise ValueError("Case references a missing meeting")
        RunRequest(meeting_id=case["meeting_id"], question=case["question"], mode=case.get("mode", "qa"))
        expected = case["expected"]
        if expected["type"] not in {"answer", "actions", "abstain", "clarify"}:
            raise ValueError("Unknown expected outcome")
        if expected["type"] == "actions" and case.get("mode") != "actions":
            raise ValueError("Action cases require actions mode")
        for quote in expected.get("gold_quotes", []):
            if not isinstance(quote, str) or not quote or meeting["transcript"].count(quote) != 1:
                raise ValueError("Gold quotes must map uniquely to the original transcript")
        split = _split(case, meeting)
        group_splits.setdefault(str(meeting.get("group_id") or meeting["meeting_id"]), set()).add(split)
        meeting_splits.setdefault(meeting["meeting_id"], set()).add(split)
    if any(len(splits) > 1 for splits in [*group_splits.values(), *meeting_splits.values()]):
        raise ValueError("Meeting or related group leaks across evaluation splits")
    return data, hashlib.sha256(raw).hexdigest()


def _configuration(settings, modes, *, fake, repetitions, split, case_ids, order_seed):
    # Explicit allowlist; never serialize Settings or credentials to reports.
    fields = ["max_context_chars",
              "llm_timeout_seconds", "retrieval_fallback", "retrieval_candidates", "standard_route_candidates", "embedding_model",
              "embedding_dimension", "embedding_num_gpu", "embedding_batch_size", "embedding_timeout",
              "ollama_url", "qdrant_url", "qdrant_collection", "vector_exact",
              "retrieval_structure", "child_chunking", "parent_chunking", "chunking_backend",
              "chunking_similarity_threshold", "chunking_min_semantic_chars", "child_max_chars",
              "parent_max_chars", "parent_window_radius", "parent_overlap_turns",
              "retrieval_pipeline", "retrieval_route_candidates", "retrieval_pool_candidates",
              "retrieval_reranking", "context_packing", "context_temporal",
              "context_use_planned_aspects", "parent_protect_dialogue_pairs", "chunking_engine",
              "semantic_child_min_chars", "semantic_child_threshold", "semantic_parent_min_chars",
              "semantic_parent_target_chars", "semantic_parent_cohesion_weight",
              "semantic_parent_boundary_penalty", "semantic_parent_size_weight",
              "semantic_context_unit_chars", "child_search_context", "dependency_context_chars",
              "parent_dependency_overlap", "source_topic_refinement", "budget_parent_passages",
              "dependency_protect_cut", "dependency_return_expansion", "model_reranker", "reranker_input",
              "query_aspect_recall", "aspect_coverage_selection"]
    return {**{key: getattr(settings, key) for key in fields},
            "jev_mode": "off" if fake else settings.jev_mode,
            "jev_model": settings.jev_model,
            "jev_accept_threshold": settings.jev_accept_threshold,
            "jev_timeout_seconds": settings.jev_timeout_seconds,
            "jev_max_state_chars": settings.jev_max_state_chars,
            "reranker_model_dir": str(settings.reranker_model_dir),
            "reranker_manifest": str(settings.reranker_manifest),
            "reranker_manifest_sha256": (hashlib.sha256(settings.reranker_manifest.read_bytes()).hexdigest()
                                         if settings.model_reranker != "none" else None),
            "chunking_profile": str(settings.chunking_profile) if settings.chunking_profile else None,
            "chunking_profile_sha256": (hashlib.sha256(settings.chunking_profile.read_bytes()).hexdigest()
                                        if settings.chunking_profile else None),
            "provider": "fake" if fake else settings.provider,
            "model": "deterministic-fixture-v1" if fake else settings.effective_model,
            "provider_endpoint": None if fake else settings.provider_endpoint,
            "thinking": None if fake else settings.effective_thinking,
            "reasoning_effort": None if fake else settings.effective_reasoning_effort,
            "max_output_tokens": settings.max_output_tokens if fake else settings.effective_max_output_tokens,
            "provider_package_versions": {} if fake else settings.provider_package_versions,
            "prompt_version": PROMPT_VERSION, "retrieval_modes": modes,
            "repetitions": repetitions, "split": split, "case_ids": sorted(case_ids),
            "order_seed": order_seed, "fake": fake,
            "retrieval_profile": "production; configured retrieval_structure with explicit chunking parameters"}


def _basic_summary(report):
    rows = report["cases"]
    return {"planned_runs": report["planned_runs"], "recorded_runs": len(rows),
            "unrun_count": report["planned_runs"] - len(rows),
            "automatic_passed": sum(bool(r["audit"]["automatic_passed"]) for r in rows),
            "runtime_failed": sum(r["status"] == "failed" for r in rows),
            "semantic_review_status": "pending_independent_review", "semantic_success_rate": None}


def run_evaluation(dataset_path: str | Path, output: str | Path, settings: Settings, **options) -> dict:
    """Drive one report at a time; concurrent writers must not lose trial records."""
    path = Path(output).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    round_id = options.pop("archive_round_id", None)
    change_note = options.pop("archive_change_note", None)
    archive_root = Path(options.pop("archive_root", "data/local/evaluation-archives"))
    summary_root = Path(options.pop("archive_summary_root", "reports/evaluation-rounds"))
    archive_context = None
    if round_id is not None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", round_id):
            raise ValueError("Invalid archive round_id")
        if not change_note or not change_note.strip():
            raise ValueError("Archived evaluations require a change note")
        round_dir = archive_root / round_id
        origin = round_dir / "producer-origin.json"
        if any(part.is_symlink() for part in [archive_root, round_dir, origin]):
            raise ValueError("Producer origin cannot use symbolic links")
        if (round_dir / "revisions").exists() and not origin.exists():
            raise ValueError("Archived round has no runner origin; use a new round ID for generation")
        round_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        expected_origin = {"schema_version": 1, "producer": "agent_evaluation.run_evaluation",
                           "report_path": str(path)}
        try:
            # Exclusive creation binds one round to one output before any model
            # factory can run, including concurrent invocations with other outputs.
            with origin.open("x", encoding="utf-8") as handle:
                json.dump(expected_origin, handle, ensure_ascii=False, sort_keys=True)
                handle.write("\n")
            origin.chmod(0o600)
        except FileExistsError:
            if origin.is_symlink():
                raise ValueError("Producer origin cannot use symbolic links") from None
            if json.loads(origin.read_text()) != expected_origin:
                raise ValueError("Round belongs to a different output; use a new round ID") from None
        source_bytes = {name: (Path(__file__).parent / name).read_bytes() for name in SOURCE_FILES}
        fingerprint = canonical_sha256({name: hashlib.sha256(raw).hexdigest()
                                        for name, raw in source_bytes.items()})
        staging = archive_root / ".staging" / round_id / fingerprint
        if any(part.is_symlink() for part in [archive_root, archive_root / ".staging",
                                             archive_root / ".staging" / round_id, staging]):
            raise ValueError("Source staging cannot use symbolic links")
        staging.mkdir(parents=True, exist_ok=True)
        for name, raw in source_bytes.items():
            target = staging / name
            if target.is_symlink():
                raise ValueError("Frozen source cannot be a symbolic link")
            if target.exists() and target.read_bytes() != raw:
                raise ValueError("Frozen source staging was modified")
            if not target.exists():
                target.write_bytes(raw)
        environment = staging / "environment.json"
        if environment.is_symlink():
            raise ValueError("Frozen environment cannot be a symbolic link")
        runtime_versions = {"python": platform.python_version(), "packages": {name: version(name) for name in
            ["langchain-openai", "langgraph", "pydantic", "httpx", "fastapi", "langgraph-checkpoint-sqlite"]}}
        if not options.get("fake", False):
            runtime_versions["packages"].update(settings.provider_package_versions)
        if environment.exists() and json.loads(environment.read_text()) != runtime_versions:
            raise ValueError("Runtime dependencies changed within the frozen round")
        if not environment.exists():
            _save(environment, runtime_versions)
        archive_context = {"round_id": round_id, "change_note": change_note,
                           "archive_root": archive_root, "summary_root": summary_root,
                           "source_snapshot": staging, "attachments": {"environment.json": environment}}
    with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another evaluator is already writing this report") from None
        preflight_archive = None
        executed_after_preflight = False
        try:
            if archive_context is None:
                result = _run_evaluation(dataset_path, output, settings, **options)
            else:
                from meeting_agent.evaluation_archive import archive_evaluation

                # This path constructs no model/retriever: freeze and verify round
                # identity before a conflicting experiment could consume API usage.
                result = _run_evaluation(dataset_path, output, settings,
                                         **{**options, "plan_only": True})
                preflight_archive = archive_evaluation(path, dataset_path, **archive_context)
                if not options.get("plan_only", False) and not result["complete"]:
                    executed_after_preflight = True
                    result = _run_evaluation(dataset_path, output, settings,
                                             **{**options, "resume": True, "plan_only": False})
        except BaseException as error:
            if archive_context is not None and preflight_archive is not None and path.exists():
                from meeting_agent.evaluation_archive import archive_evaluation

                try:
                    archive_evaluation(path, dataset_path, failure_reason=type(error).__name__,
                                       **archive_context)
                except Exception as archive_error:
                    options.get("progress", print)(f"Archive unavailable: {type(archive_error).__name__}; preserved report remains at {path}")
            raise
        else:
            if archive_context is not None:
                from meeting_agent.evaluation_archive import archive_evaluation

                archived = (archive_evaluation(path, dataset_path, **archive_context)
                            if executed_after_preflight else preflight_archive)
                options.get("progress", print)(json.dumps({"archive": archived}, ensure_ascii=False))
            return result
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _run_evaluation(dataset_path: str | Path, output: str | Path, settings: Settings, *,
                   modes=("bm25",), split="all", case_ids=None, repetitions=1,
                   max_cases=100, max_runs=300, order_seed=0, resume=False, fake=False,
                   allow_fallback=False, runtime_dir=None, stop_after_failures=2,
                   model_factory=None, retriever_factory=None, progress=print, plan_only=False) -> dict:
    """Resume skips recorded failures and successes; frozen inputs must match.

    A new report or repetition is required to rerun a recorded failure. Durable
    idempotency keys prevent silently repeating already completed generation.
    """
    path = Path(output).resolve()
    dataset, dataset_sha = load_dataset(dataset_path)
    modes, case_ids = list(modes), case_ids or []
    if not modes or len(set(modes)) != len(modes) or any(m not in MODES for m in modes):
        raise ValueError("Select unique bm25/dense/hybrid modes")
    if not 1 <= repetitions <= 10 or not 1 <= max_runs <= 1000 or not 1 <= max_cases <= 1000:
        raise ValueError("Explicit bounded cases, runs and repetitions are required")
    if stop_after_failures < 1:
        raise ValueError("stop_after_failures must be positive")
    if not fake and not settings.is_real_provider:
        raise ValueError("Real provider required unless --fake is explicitly selected")
    meetings = {m["meeting_id"]: m for m in dataset["meetings"]}
    if set(case_ids) - {c["case_id"] for c in dataset["cases"]}:
        raise ValueError("Unknown selected case IDs")
    selected = [c for c in dataset["cases"] if (split == "all" or _split(c, meetings[c["meeting_id"]]) == split)
                and (not case_ids or c["case_id"] in case_ids)]
    if not selected or len(selected) > max_cases or len(selected) * len(modes) * repetitions > max_runs:
        raise ValueError("Selected matrix exceeds explicit case/run bounds or is empty")
    identity = hashlib.sha256(str(path).encode()).hexdigest()[:20]
    runtime = Path(runtime_dir or settings.data_dir / "agent-evaluation" / identity).resolve()
    configured = settings.model_copy(update={"data_dir": runtime, "retrieval_fallback": allow_fallback})
    configuration = _configuration(configured, modes, fake=fake, repetitions=repetitions,
                                   split=split, case_ids=case_ids, order_seed=order_seed)
    configuration["stop_after_failures"] = stop_after_failures
    config_sha = canonical_sha256(configuration)
    sources = {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest() for name in SOURCE_FILES}
    rng, planned = random.Random(order_seed), []
    for repetition in range(1, repetitions + 1):
        for case in selected:
            shuffled = list(modes)
            rng.shuffle(shuffled)
            meeting = meetings[case["meeting_id"]]
            for mode in shuffled:
                planned.append({"evaluation_id": canonical_sha256([case["case_id"], mode, repetition])[:24],
                                "case_id": case["case_id"], "retrieval_mode": mode, "repetition": repetition,
                                "expected_type": case["expected"]["type"],
                                "source_meeting_id": meeting["meeting_id"],
                                "group_id": meeting.get("group_id") or meeting["meeting_id"],
                                "split": _split(case, meeting)})
    if path.exists():
        if not resume:
            raise ValueError("Refusing to overwrite an existing report; use --resume with the same frozen inputs")
        report = json.loads(path.read_text())
        if (report.get("dataset_sha256") != dataset_sha or report.get("config_sha256") != config_sha
                or report.get("configuration") != configuration
                or report.get("source_sha256") != sources or report.get("planned_evaluations") != planned
                or report.get("runtime_dir") != str(runtime)):
            raise ValueError("Resume requires identical dataset, source, configuration, plan and runtime")
        if (report.get("schema_version") != 2 or report.get("kind") != "agent_end_to_end_evaluation"
                or report.get("planned_runs") != len(planned)):
            raise ValueError("Invalid report schema or planned denominator")
        recorded = [r["evaluation_id"] for r in report["cases"]]
        if len(set(recorded)) != len(recorded) or not set(recorded) <= {p["evaluation_id"] for p in planned}:
            raise ValueError("Invalid recorded evaluation IDs")
        plans_by_id = {p["evaluation_id"]: p for p in planned}
        cases_by_id = {c["case_id"]: c for c in selected}
        for row in report["cases"]:
            item = plans_by_id[row["evaluation_id"]]
            case = cases_by_id[item["case_id"]]
            if (any(row.get(k) != v for k, v in item.items())
                    or row.get("expected") != case["expected"] or row.get("question") != case["question"]
                    or row.get("mode") != case.get("mode", "qa")):
                raise ValueError("Recorded run no longer matches its frozen case and plan")
        if report.get("complete") and len(recorded) != len(planned):
            raise ValueError("Complete report is missing planned evaluations")
        if report.get("summary") != _basic_summary(report):
            raise ValueError("Report summary does not match its recorded evaluations")
        if report.get("complete"):
            return report
        if not (runtime / "business.db").exists() and (recorded or report.get("stop_reason") != "plan_only"):
            raise ValueError("Resume runtime is missing; refusing to silently repeat model calls")
    else:
        if resume:
            raise ValueError("Resume report does not exist")
        report = {"schema_version": 2, "kind": "agent_end_to_end_evaluation", "created_at": _now(),
                  "dataset_id": dataset["dataset_id"], "dataset_sha256": dataset_sha,
                  "config_sha256": config_sha, "configuration": configuration, "source_sha256": sources,
                  "python": platform.python_version(), "runtime_dir": str(runtime),
                  "annotation_provenance": dataset.get("annotation_provenance", "unspecified"),
                  "human_verified": dataset.get("human_verified", False),
                  "dataset_provenance": {key: dataset.get(key) for key in
                      ("human_verified", "annotation_provenance", "annotation_status", "human_review_metadata")},
                  "planned_runs": len(planned), "planned_evaluations": planned,
                  "cases": [], "complete": False, "sessions": [],
                  "limitations": ["Automatic checks do not establish semantic correctness.",
                      "No proposal is approved or executed by this runner.",
                      "Fake mode measures workflow plumbing only, never model quality.",
                      "All planned runs, including failures/unrun cases, remain in task-success denominators.",
                      "Production enhanced BM25 and controlled component BM25 are distinct baselines.",
                      "Monetary cost is unknown unless a separate versioned pricing policy is supplied."]}
    report["sessions"].append({"started_at": _now(), "resume": resume})
    report.pop("stop_reason", None)
    report["summary"] = _basic_summary(report)
    _save(path, report)
    if plan_only:
        report["stop_reason"] = "plan_only"
        report["sessions"][-1]["finished_at"] = _now()
        _save(path, report)
        return report
    workspace = "evaluation-" + identity
    factory = model_factory or (lambda cfg: FakeModel() if fake else make_model(cfg))
    retrieve_factory = retriever_factory or RetrievalService
    by_case = {c["case_id"]: c for c in selected}
    recorded = {r["evaluation_id"] for r in report["cases"]}
    runtime.mkdir(parents=True, exist_ok=True)
    with ExitStack() as resources:
        store = Store(runtime / "business.db")
        resources.callback(store.close)
        mapping = {}
        for source_id in dict.fromkeys(c["meeting_id"] for c in selected):
            meeting = meetings[source_id]
            saved, _ = store.import_meeting(workspace, dataset_sha + ":" + source_id,
                MeetingInput.model_validate({k: meeting.get(k) for k in ("title", "meeting_date", "transcript")}))
            mapping[source_id] = saved["meeting_id"]
        flows, retrievers = {}, {}
        for mode in modes:
            cfg = configured.model_copy(update={"retrieval_mode": mode})
            retriever = retrieve_factory(cfg)
            resources.callback(retriever.close)
            retrievers[mode] = retriever
            flow = Workflow(store, factory(cfg), runtime / f"checkpoints-{mode}.db",
                            max_context_chars=cfg.max_context_chars, retriever=retriever)
            resources.callback(flow.close)
            flows[mode] = flow
        indexed, failures = set(), 0
        for item in planned:
            if item["evaluation_id"] in recorded:
                continue
            case, mode = by_case[item["case_id"]], item["retrieval_mode"]
            meeting_id = mapping[item["source_meeting_id"]]
            report["in_progress"] = item["evaluation_id"]
            _save(path, report)
            started, build_info = time.monotonic(), None
            workflow_started = None
            try:
                if mode != "bm25" and (mode, meeting_id) not in indexed:
                    try:
                        build_info = retrievers[mode].index_meeting(workspace, meeting_id, store.get_chunks(workspace, meeting_id))
                        indexed.add((mode, meeting_id))
                    except Exception as exc:
                        build_info = {"status": "error", "error_class": type(exc).__name__}
                        if not allow_fallback:
                            raise
                workflow_started = time.monotonic()
                run = flows[mode].start(workspace, RunRequest(meeting_id=meeting_id,
                    question=case["question"], mode=case.get("mode", "qa"), idempotency_key=item["evaluation_id"]))
                if run["status"] == "running":
                    run = flows[mode].retry(workspace, run["run_id"])
                events = store.list_events(workspace, run["run_id"])
            except Exception as exc:
                run = {"status": "failed", "result": None,
                       "error": {"code": "EVALUATION_INFRASTRUCTURE_FAILED", "error_class": type(exc).__name__}}
                events = []
            audit = check_case(case, run, len(store.list_tasks(workspace)))
            diagnostics = (run.get("result") or {}).get("retrieval_diagnostics", {})
            row = {**item, "question": case["question"], "mode": case.get("mode", "qa"),
                   "expected": case["expected"], "tags": case.get("tags", []),
                   "human_verified": case.get("human_verified", False),
                   "source_review": case.get("source_review"),
                   "run_id": run.get("run_id"), "status": run["status"], "error": run.get("error"),
                   "result": run.get("result"), "events": events, "audit": audit,
                   "latency_ms": round((time.monotonic() - (workflow_started or started)) * 1000, 2),
                   "total_latency_ms": round((time.monotonic() - started) * 1000, 2),
                   "index_preparation_ms": round(((workflow_started or time.monotonic()) - started) * 1000, 2),
                   "latency_scope": "full workflow excluding index preparation; infrastructure failures use failed attempt latency",
                   "index_build": build_info, "actual_retrieval_mode": diagnostics.get("actual_mode"),
                   "fallback": diagnostics.get("fallback", False), "completed_at": _now()}
            report["cases"].append(row)
            report.pop("in_progress", None)
            report["summary"] = _basic_summary(report)
            _save(path, report)
            progress(json.dumps({"completed": len(report["cases"]), "planned": len(planned),
                                 "case_id": case["case_id"], "retrieval_mode": mode,
                                 "status": row["status"], "automatic_passed": audit["automatic_passed"],
                                 "latency_ms": row["latency_ms"]}, ensure_ascii=False))
            failures = failures + 1 if row["status"] == "failed" else 0
            if failures >= stop_after_failures:
                report["stop_reason"] = "consecutive_runtime_failures"
                break
    report["complete"] = len(report["cases"]) == len(planned)
    report["finished_at"] = _now()
    report["sessions"][-1]["finished_at"] = report["finished_at"]
    report["summary"] = _basic_summary(report)
    _save(path, report)
    return report
