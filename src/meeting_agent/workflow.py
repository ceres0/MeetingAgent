"""Durable, evidence-grounded LangGraph workflow with local human approval.

The checkpoint and business database deliberately have separate transactions.
Business writes must be replay-safe; get() repairs a missed final run projection
from its checkpoint. flock serializes graph operations across local processes.
This is a single-machine MVP, not a distributed locking protocol.
"""

import fcntl
import json
import math
import re
import sqlite3
import threading
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from meeting_agent.action_reconciliation import (
    normalize_scan_candidates,
    validate_coalesced_actions,
)
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.full_scan import (
    candidate_groups,
    coverage,
    fingerprint,
    plan_windows,
    window_evidence,
)
from meeting_agent.hybrid_retrieval import RetrieverPort
from meeting_agent.provider import PROTOCOL_ERROR_CODES, REFACTOR_CONTRACT_VERSION, ModelPort
from meeting_agent.retrieval import _fusion_tokens, _source_window, retrieve_for_question
from meeting_agent.review_anchors import validate_action_review, validate_review_anchors
from meeting_agent.review_packets import handoff_actions
from meeting_agent.schemas import (
    AnchoredReviewIssue,
    ApprovalRequest,
    Chunk,
    CoverageReview,
    Draft,
    Plan,
    ResponseInfo,
    ReviewIssue,
    RunRequest,
)
from meeting_agent.semantic_dates import normalize_action_due_date
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store
from meeting_agent.validation import (
    GROUNDING_LIMITATIONS,
    is_human_completable_error,
    validate_draft,
)


class AgentState(TypedDict, total=False):
    workspace_id: str
    run_id: str
    meeting_id: str
    question: str
    mode: str
    plan: dict
    evidence: list[dict]
    draft: dict
    usage: list[dict]
    validation_errors: list[str]
    repair_count: int
    proposal_hash: str
    decision: str
    tasks: list[dict]
    status: str
    next_step: str
    retrieval_diagnostics: dict
    retrieval_filters: dict | None
    review_required: bool
    reviewed_attempt: int
    coverage_review: dict
    draft_history: list[dict]
    response: dict
    citation_selection: dict
    evidence_units: list[dict]
    task_type: str
    refactor: bool
    source_revision: str
    config_snapshot: dict
    coverage: dict
    evidence_gaps: list[str]
    actor_id: str
    terminal_reason: str
    supplemental_retrieval_rounds_used: int
    candidate_preview: list[dict]
    human_review_resolution: dict


class NodeExecutionError(RuntimeError):
    """A safe exception: raw provider/storage messages never reach checkpoints."""


class BudgetExhausted(NodeExecutionError):
    """A persisted run budget cannot be replenished by graph replay."""


class UnexplainedCandidates(ValueError):
    """A parsed reconciliation omitted candidate identities without a relation."""

    def __init__(self, item_ids):
        super().__init__("reconciliation cannot silently discard candidates")
        self.item_ids = sorted(set(item_ids))


class InvalidReconciliation(ValueError):
    """A parsed reconciliation has an invalid candidate disposition ledger."""

    def __init__(self, errors):
        super().__init__("invalid reconciliation ledger")
        self.errors = errors


class Workflow:
    def __init__(
        self,
        store: Store,
        model: ModelPort,
        checkpoint_path: str | Path,
        *,
        max_context_chars: int = 6000,
        retriever: RetrieverPort | None = None,
        refactor_enabled: bool = False,
        scan_window_chars: int = 2400,
        scan_overlap_chars: int = 240,
        max_scan_windows: int = 128,
        max_scan_candidates: int = 256,
        max_model_calls: int = 512,
        review_batch_size: int = 8,
        max_input_chars: int = 8_000_000,
        max_output_chars: int = 32_768_000,
        max_processing_seconds: int = 36_000,
        max_output_chars_per_call: int = 64_000,
        specialist_review_enabled: bool = False,
    ):
        if max_context_chars < 1:
            raise ValueError("max_context_chars must be positive")
        self.store = store
        self.model = model
        self.max_context_chars = max_context_chars
        self.retriever = retriever
        self.refactor_enabled = refactor_enabled
        from meeting_agent.provider import FakeModel

        # ModelPort's legacy contract does not require the specialist stages.
        # Ports overriding complete() opt in explicitly; the unchanged offline
        # adapter and the built-in structured providers already implement them.
        supports_specialists = (getattr(model, "supports_specialist_review", False)
                                or getattr(type(model), "complete", None) is FakeModel.complete)
        self.specialist_review_enabled = bool(specialist_review_enabled and supports_specialists)
        self.refactor_options = {"scan_window_chars": scan_window_chars, "scan_overlap_chars": scan_overlap_chars,
                                 "max_scan_windows": max_scan_windows, "max_scan_candidates": max_scan_candidates,
                                 "max_model_calls": max_model_calls, "review_batch_size": review_batch_size,
                                 "max_input_chars": max_input_chars, "max_output_chars": max_output_chars,
                                 "max_processing_seconds": max_processing_seconds, "max_output_chars_per_call": max_output_chars_per_call,
                                 "specialist_review_enabled": self.specialist_review_enabled}
        if scan_window_chars < 1 or scan_overlap_chars < 0 or min(max_scan_windows, max_scan_candidates, max_model_calls, review_batch_size, max_input_chars, max_output_chars, max_processing_seconds, max_output_chars_per_call) < 1:
            raise ValueError("invalid refactor bounds")
        self.checkpoint_path = Path(checkpoint_path).expanduser().resolve()
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.checkpoint_path.with_suffix(self.checkpoint_path.suffix + ".lock")
        self._thread_lock = threading.RLock()
        self._closed = False
        self._active_actor = "local-cli"
        self._connection = sqlite3.connect(str(self.checkpoint_path), check_same_thread=False)
        self._connection.execute("PRAGMA busy_timeout=30000")
        self._checkpointer = SqliteSaver(self._connection)
        graph = StateGraph(AgentState)
        for name in ["plan", "retrieve", "draft", "validate", "review", "proposal", "approval", "execute", "full_scan"]:
            graph.add_node(name, self._guard(name, getattr(self, f"_{name}")))
        graph.add_edge(START, "plan")
        graph.add_conditional_edges("plan", lambda state: "full_scan" if state.get("task_type") == "full_actions" else "retrieve",
                                    {"full_scan": "full_scan", "retrieve": "retrieve"})
        graph.add_conditional_edges("full_scan", lambda state: state["next_step"], {"proposal": "proposal", "end": END})
        graph.add_edge("retrieve", "draft")
        graph.add_edge("draft", "validate")
        graph.add_conditional_edges(
            "validate", lambda state: state["next_step"],
            {"repair": "draft", "review": "review", "proposal": "proposal", "end": END},
        )
        graph.add_conditional_edges(
            "review", lambda state: state["next_step"],
            {"repair": "draft", "validated": "validate", "end": END},
        )
        graph.add_edge("proposal", "approval")
        graph.add_node("human_review", lambda state: {})
        graph.add_conditional_edges("human_review", lambda state: state["next_step"],
                                    {"approval": "approval", "end": END})
        graph.add_conditional_edges(
            "approval", lambda state: state["decision"],
            {"approve": "execute", "reject": END},
        )
        graph.add_edge("execute", END)
        self.graph = graph.compile(checkpointer=self._checkpointer)

    @contextmanager
    def _locked(self):
        with self._thread_lock:
            if self._closed:
                raise RuntimeError("workflow is closed")
            with self._lock_path.open("a+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    @staticmethod
    def _config(workspace_id: str, run_id: str) -> dict:
        # Length-prefix workspace IDs so caller-controlled separators cannot alias.
        return {"configurable": {"thread_id": f"{len(workspace_id)}:{workspace_id}:{run_id}"}}

    @staticmethod
    def _initial(run: dict) -> AgentState:
        return {
            key: run[key] for key in ["workspace_id", "run_id", "meeting_id", "question", "mode"]
        } | {"status": "running", "usage": [], "repair_count": 0, "validation_errors": [],
             "retrieval_filters": run.get("retrieval_filters"),
             "refactor": bool(run.get("workflow_version")), "task_type": run.get("task_type", "legacy"),
             "source_revision": run.get("source_revision"), "config_snapshot": run.get("config_snapshot", {})}

    def _event(self, state: AgentState, event: str, data: dict):
        self.store.append_event(state["workspace_id"], state["run_id"], event, data)

    @staticmethod
    def _safe_usage(raw: dict) -> dict:
        # Unknown network usage stays unknown; it is never presented as zero cost.
        numeric = {
            "input_tokens", "output_tokens", "latency_ms", "requests", "schema_retries",
            "transport_retries", "total_tokens", "cache_read_input_tokens",
            "truncation_retries",
            "known_input_tokens", "known_output_tokens", "known_cost_usd", "retries",
            "min_probability", "threshold",
        }
        safe: dict[str, Any] = {}
        for key in numeric:
            if (isinstance(raw.get(key), (int, float)) and not isinstance(raw[key], bool)
                    and math.isfinite(raw[key]) and raw[key] >= 0):
                safe[key] = raw[key]
            elif key in {"input_tokens", "output_tokens"} and key in raw and raw[key] is None:
                safe[key] = None
        if "cost_usd" in raw:
            value = raw["cost_usd"]
            safe["cost_usd"] = value if (isinstance(value, (int, float)) and not isinstance(value, bool)
                                         and math.isfinite(value) and value >= 0) else None
        for key in ["provider", "model", "requested_model", "prompt_version"]:
            if isinstance(raw.get(key), str):
                safe[key] = raw[key][:200]
        for key in ["configured_thinking", "effective_thinking"]:
            if raw.get(key) in {"enabled", "disabled"}:
                safe[key] = raw[key]
        if raw.get("recovery_mode") in {"none", "non_thinking_compact"}:
            safe["recovery_mode"] = raw["recovery_mode"]
        for key in ["fake", "unknown_usage", "cost_known", "jev_fallback", "fallback"]:
            if isinstance(raw.get(key), bool):
                safe[key] = raw[key]
        if raw.get("jev_mode") in {"off", "shadow", "cascade"}:
            safe["jev_mode"] = raw["jev_mode"]
        for key in ("jev_outcome", "outcome"):
            if raw.get(key) in {"pass", "refer", "skipped", "error"}:
                safe[key] = raw[key]
        if raw.get("skip_reason") in {"ineligible", "state_budget"}:
            safe["skip_reason"] = raw["skip_reason"]
        if isinstance(raw.get("checks"), dict):
            safe["checks"] = {
                key: value for key, value in list(raw["checks"].items())[:64]
                if isinstance(key, str) and re.fullmatch(r"(?:coverage|scope|consistency|references|(?:claim|action|owner|date)_\d{1,2})", key)
                and isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) and 0 <= value <= 1
            }
        # Exactly one component level. Never persist arbitrary client metadata or state.
        for key in ("decision_usage", "generation_usage"):
            component = raw.get(key)
            if isinstance(component, dict):
                safe[key] = Workflow._safe_usage({name: value for name, value in component.items()
                                                 if name not in {"decision_usage", "generation_usage"}})
            elif key in raw:
                safe[key] = None
        if isinstance(raw.get("finish_reasons"), list):
            safe["finish_reasons"] = [reason for reason in raw["finish_reasons"]
                                      if reason in {"stop", "length", "tool_calls", "content_filter", "insufficient_system_resource"}]
        if raw.get("error_code") in {
            "MODEL_OUTPUT_TRUNCATED", "MODEL_OUTPUT_FILTERED", "MODEL_SCHEMA_INVALID",
            "PROVIDER_TRANSIENT_ERROR", "PROVIDER_REQUEST_REJECTED", "PROVIDER_CLIENT_ERROR",
            "JEV_RESPONSE_INVALID", "JEV_REQUEST_REJECTED", "JEV_TRANSIENT_ERROR",
            "JEV_CLIENT_ERROR", "JEV_STATE_TOO_LARGE", "JEV_API_KEY_REQUIRED",
            "JEV_MODEL_INVALID", "JEV_API_KEY_MISSING", "JEV_REQUEST_INVALID",
            "JEV_TRANSPORT_ERROR", "JEV_AUTH_ERROR", "JEV_CREDITS_ERROR", "JEV_RATE_LIMIT", "JEV_HTTP_ERROR",
        }:
            safe["error_code"] = raw["error_code"]
        if isinstance(raw.get("schema_diagnostics"), list):
            safe["schema_diagnostics"] = []
            for item in raw["schema_diagnostics"][:3]:
                if not isinstance(item, dict):
                    continue
                record = {"error": item.get("error") if isinstance(item.get("error"), str) and item["error"] in {
                    "schema_validation", "json_syntax", "response_kind_changed", "review_anchor_invalid"} else "schema_validation"}
                for key in ["observed_kind", "locked_kind"]:
                    record[key] = item.get(key) if isinstance(item.get(key), str) and item[key] in {"answer", "actions", "abstain", "clarify"} else None
                for key in ["answer_items", "action_items"]:
                    record[key] = item.get(key) if type(item.get(key)) is int and 0 <= item[key] <= 100 else None
                types = item.get("error_types") if isinstance(item.get("error_types"), list) else []
                record["error_types"] = [kind for kind in types if isinstance(kind, str) and kind in {
                    "missing", "value_error", "literal_error", "extra_forbidden", "string_type", "list_type",
                    "dict_type", "too_short", "too_long", "model_type", "string_too_short", "string_too_long"}][:8]
                if isinstance(item.get("validation_code"), str) and item["validation_code"] in PROTOCOL_ERROR_CODES:
                    record["validation_code"] = item["validation_code"]
                safe["schema_diagnostics"].append(record)
        return safe

    def _guard(self, name: str, node: Callable) -> Callable:
        def guarded(state: AgentState):
            try:
                update = node(state)
                self._event(state, "node.completed", {"node": name})
                return update
            except (GraphInterrupt, BudgetExhausted):
                raise
            except Exception as exc:
                if getattr(exc, "code", None) == "MODEL_OUTPUT_BUDGET_EXCEEDED":
                    raise BudgetExhausted("provider output character bound exceeded") from None
                try:
                    raw_usage = getattr(exc, "usage", None)
                    if isinstance(raw_usage, dict):
                        self._event(state, "model.usage", {
                            "stage": name, "outcome": "failed", **self._safe_usage(raw_usage),
                        })
                    self._event(state, "node.failed", {"node": name, "code": "NODE_EXECUTION_FAILED"})
                except Exception:
                    # A failing event store must not expose a raw DB error through
                    # LangGraph's error checkpoint. The node still fails below.
                    pass
                raise NodeExecutionError(f"Workflow node {name} failed") from None
        return guarded

    def _complete(self, state: AgentState, stage: str, payload: dict) -> tuple[dict, list[dict]]:
        if state.get("refactor"):
            output, raw_usage = self._durable_complete(state, stage, payload)
        else:
            output, raw_usage = self.model.complete(stage, payload)
        if raw_usage.get("cache_reused"):
            # Historical physical usage remains in run_operations. A cache hit
            # is a logical stage invocation with no new transport or billing.
            usage = {"stage": stage, "outcome": "reused", "cache_reused": True,
                     "requests": 0, "input_tokens": 0, "output_tokens": 0,
                     "latency_ms": 0, "cost_usd": 0, "unknown_usage": False}
            return output, [*state.get("usage", []), usage]
        usage = {"stage": stage, "outcome": "completed", **self._safe_usage(raw_usage)}
        self._event(state, "model.usage", usage)
        return output, [*state.get("usage", []), usage]

    def _initialize_refactor(self, run: dict, request: RunRequest) -> dict:
        requested = getattr(request, "task_type", None)
        if not (self.refactor_enabled or requested or getattr(request, "scope", "auto") != "auto"):
            return run
        task_type = requested or ("full_actions" if request.mode == "actions" and (
            getattr(request, "scope", "auto") == "full" or (getattr(request, "scope", "auto") == "auto" and re.search(r"全部|所有|\ball\b", request.question, re.I))
        ) else "targeted_actions" if request.mode == "actions" else "targeted_qa")
        if task_type == "full_actions" and request.retrieval_filters is not None:
            raise Conflict("full_actions does not support metadata filters; use targeted_actions")
        if getattr(self.model, "provider_name", None) == "openai-codex" or type(self.model).__module__.endswith("jev_review"):
            raise Conflict("provider cannot guarantee strict attempt and output bounds", "provider_budget_unsupported")
        meeting = self.store.get_meeting(run["workspace_id"], run["meeting_id"])
        model_configuration = self.model._configuration() if hasattr(self.model, "_configuration") else {}
        # Only explicitly named nonsecret settings enter this immutable snapshot.
        retrieval_snapshot = self._retrieval_snapshot()
        from meeting_agent.prompts import PROMPT_VERSION
        config = {**self.refactor_options, "max_context_chars": self.max_context_chars,
                  "model_class": type(self.model).__name__, "model_configuration": model_configuration,
                  "retrieval": retrieval_snapshot, "prompt_version": PROMPT_VERSION,
                  "refactor_contract_version": REFACTOR_CONTRACT_VERSION}
        if self.specialist_review_enabled:
            from meeting_agent.specialist_review import SPECIALIST_REVIEW_VERSION
            config["specialist_review_version"] = SPECIALIST_REVIEW_VERSION
        self.store.initialize_refactor_run(run["workspace_id"], run["run_id"], {
            "task_type": task_type, "scope": getattr(request, "scope", "auto"),
            "workflow_version": "reliability-v1", "state_schema_version": 2,
            "source_revision": meeting["source_revision"], "config_snapshot": config,
            "config_fingerprint": fingerprint(config),
        }, {"model_calls": self.refactor_options["max_model_calls"], "content_repairs": 1,
            "supplemental_retrievals": 1, "input_chars": self.refactor_options["max_input_chars"],
            "output_chars": self.refactor_options["max_output_chars"],
            "processing_seconds": self.refactor_options["max_processing_seconds"]})
        return self.store.get_run(run["workspace_id"], run["run_id"])

    def _consume(self, state: AgentState, kind: str, key: str):
        try:
            return self.store.consume_budget(state["workspace_id"], state["run_id"], kind, key)
        except (Conflict, Forbidden):
            self._event(state, "budget.exhausted", {"kind": kind})
            raise BudgetExhausted("persisted run budget exhausted") from None

    def _durable_complete(self, state: AgentState, stage: str, payload: dict) -> tuple[dict, dict]:
        from meeting_agent.provider import model_attempt_hook
        self._assert_source(state)
        digest = fingerprint(payload)
        prefix = f"stage:{stage}:{digest}:"
        durable = self.store.get_refactor_run(state["workspace_id"], state["run_id"])
        previous = [item for item in durable["operations"] if item["kind"] == "stages" and item["operation_key"].startswith(prefix)]
        for item in previous:
            if item["status"] == "completed":
                self._event(state, "stage.reused", {"stage": stage})
                return item["result"]["output"], {**item["result"]["usage"], "cache_reused": True}
        key = prefix + str(len(previous) + 1)
        self.store.reserve_operation(state["workspace_id"], state["run_id"], key, digest, kind="stages", units=0)
        hook_aware = bool(getattr(self.model, "supports_attempt_hook", False))
        exact = bool(getattr(self.model, "supports_exact_attempt_budget", False))
        options = state["config_snapshot"]
        output_limit = options.get("max_output_chars_per_call", 64000)
        estimate = len(json.dumps(payload, ensure_ascii=False)) + 32000
        timeout = math.ceil(getattr(getattr(self.model, "settings", None), "llm_timeout_seconds", 60))
        def reserve(index, context=None, count=1):
            context = context or {}
            try:
                self.store.reserve_model_attempt(state["workspace_id"], state["run_id"], f"{key}:attempt:{index}",
                    input_chars=int(context.get("input_chars", estimate)) * count,
                    output_chars=output_limit * count,
                    processing_seconds=int(context.get("processing_seconds", timeout)) * count,
                    attempts=count)
            except (Conflict, Forbidden):
                self._event(state, "budget.exhausted", {"kind": "model_attempt", "stage": stage})
                raise BudgetExhausted("persisted model attempt budget exhausted") from None
        # Built-in network adapters report each physical invocation. Offline and
        # legacy custom ports reserve before entry; six is the conservative old
        # adapter bound, not a claim about unobservable third-party internals.
        prepaid = 0 if exact else (1 if hook_aware else 6)
        if prepaid:
            reserve(0, count=prepaid)
        attempts = 0
        def before_attempt(context):
            nonlocal attempts
            attempts += 1
            if attempts > prepaid:
                reserve(attempts, context)
            self._event(state, "model.attempt", {"stage": stage, "attempt": attempts,
                **{name: context.get(name, 0) for name in ("schema_retries", "transport_retries", "truncation_retries")}})
        try:
            with model_attempt_hook(before_attempt, context={"max_output_chars": output_limit}):
                output, usage = self.model.complete(stage, payload)
            if len(json.dumps(output, ensure_ascii=False)) > output_limit:
                raise BudgetExhausted("per-call output character bound exceeded")
            if stage in {"extract_window", "reconcile_actions"}:
                if not isinstance(output, dict) or not isinstance(output.get("actions"), list):
                    raise ValueError("extraction requires explicit actions array")
                Draft.model_validate({name: value for name, value in output.items() if name in Draft.model_fields})
            self.store.complete_operation(state["workspace_id"], state["run_id"], key,
                                          {"output": output, "usage": self._safe_usage(usage)})
            return output, usage
        except BaseException:
            # Process death leaves the reserved attempt charged. Ordinary errors
            # are durable too; a subsequent attempt receives a new operation key.
            self.store.fail_operation(state["workspace_id"], state["run_id"], key, "MODEL_STAGE_FAILED")
            raise

    def _retrieval_snapshot(self) -> dict:
        settings = getattr(self.retriever, "settings", None)
        if settings is None:
            return {}
        values = settings.model_dump(mode="json") if hasattr(settings, "model_dump") else vars(settings)
        prefixes = ("retrieval_", "context_", "chunking_", "child_", "parent_", "semantic_", "dependency_", "source_topic_", "budget_parent_", "query_aspect_", "aspect_coverage_", "linked_parent_")
        return {key: value for key, value in values.items() if key.startswith(prefixes) or key in {"model_reranker", "reranker_input", "embedding_model", "embedding_dimension"}}

    def _assert_source(self, state: AgentState) -> dict:
        meeting = self.store.get_meeting(state["workspace_id"], state["meeting_id"])
        from meeting_agent.prompts import PROMPT_VERSION
        config = state.get("config_snapshot", {})
        if config.get("specialist_review_enabled"):
            from meeting_agent.specialist_review import SPECIALIST_REVIEW_VERSION
            if config.get("specialist_review_version") != SPECIALIST_REVIEW_VERSION:
                raise Conflict("frozen specialist contract differs; create a new run")
        if config.get("refactor_contract_version") != REFACTOR_CONTRACT_VERSION:
            raise Conflict("frozen refactor contract differs; restore configuration or create a new run")
        if config.get("prompt_version", PROMPT_VERSION) != PROMPT_VERSION or config.get("retrieval", {}) != self._retrieval_snapshot():
            raise Conflict("frozen prompt or retrieval configuration differs; restore configuration or create a new run")
        expected = state.get("config_snapshot", {}).get("model_configuration", {})
        actual = self.model._configuration() if hasattr(self.model, "_configuration") else {}
        if expected != actual:
            raise Conflict("frozen model configuration differs; restore configuration or create a new run")
        if state.get("source_revision") != meeting["source_revision"]:
            raise Conflict("source revision changed; create a new run")
        return meeting

    def _claim_repair(self, state: AgentState) -> bool:
        if not state.get("refactor"):
            return True
        # A stable decision key makes a crash after this write replay-safe. The
        # shared checkpoint repair_count prevents validate/review obtaining two.
        try:
            self.store.consume_budget(state["workspace_id"], state["run_id"], "content_repairs", "shared-content-repair")
            self._event(state, "repair.claimed", {"kind": "content_error", "round": 1})
            return True
        except (Conflict, Forbidden):
            return False

    def _validation_options(self, state: AgentState) -> dict:
        if not state.get("refactor"):
            return {}
        meeting = self._assert_source(state)
        return {"evidence_units": build_evidence_units(state.get("evidence", []), max_unit_chars=400),
                "workspace_id": state["workspace_id"], "meeting_id": state["meeting_id"],
                "source_revision": state["source_revision"], "transcript": meeting["transcript"],
                "strict_semantics": True, "meeting_date": meeting.get("meeting_date"),
                "meeting_timezone": meeting.get("meeting_timezone")}

    def _supplement(self, state: AgentState, evidence: list[dict], gaps: list[str]) -> list[dict]:
        durable = self.store.get_refactor_run(state["workspace_id"], state["run_id"])
        cached = next((op for op in durable["operations"] if op["operation_key"] == "supplemental-result" and op["status"] == "completed"), None)
        if cached:
            return cached["result"]["evidence"]
        self.store.consume_budget(state["workspace_id"], state["run_id"], "supplemental_retrievals", "one-supplemental-round")
        queries = [f"{state['question'][:160]} {gap}"[:300] for gap in gaps[:3]] or [state["question"][:300]]
        chunks = self.store.get_chunks(state["workspace_id"], state["meeting_id"])
        if self.retriever is not None:
            options = {"filters": state["retrieval_filters"]} if state.get("retrieval_filters") else {}
            found, diagnostics = self.retriever.retrieve(state["workspace_id"], state["meeting_id"], chunks,
                state["question"], queries, max_chars=state["config_snapshot"]["max_context_chars"], **options)
        elif state.get("retrieval_filters"):
            from meeting_agent.config import Settings
            from meeting_agent.hybrid_retrieval import RetrievalService
            retriever = RetrievalService(Settings(_env_file=None))
            try:
                found, diagnostics = retriever.retrieve(state["workspace_id"], state["meeting_id"], chunks,
                    state["question"], queries, max_chars=state["config_snapshot"]["max_context_chars"],
                    filters=state["retrieval_filters"])
            finally:
                retriever.close()
        else:
            found, diagnostics = retrieve_for_question(chunks, state["question"], queries,
                max_chars=state["config_snapshot"]["max_context_chars"])
        merged = {item["chunk_id"]: item for item in evidence}
        for item in found:
            merged[item.chunk_id] = item.model_dump()
        result = list(merged.values())
        limit = state["config_snapshot"]["max_context_chars"]
        offered_chars = sum(len(item["text"]) for item in result)
        if offered_chars > limit:
            # Reuse the existing source-window packer. Missing aspects receive
            # the original-query priority, while the original user question
            # remains a planned route so earlier answer evidence can survive.
            terms = set(_fusion_tokens(" ".join([state["question"], *gaps])))
            window_limit = min(limit, max(1800, limit // 2))
            bounded = []
            for item in result:
                chunk = Chunk.model_validate(item)
                # The baseline packer only crops one overlong fallback result.
                # Bound each offered span first so both retrieval rounds retain
                # a chance to contribute intact, query-bearing source turns.
                if len(chunk.text) > window_limit:
                    chunk = _source_window(chunk, terms, window_limit, prefer_late=False)
                if chunk is not None:
                    bounded.append(chunk)
            packed, packing = retrieve_for_question(
                bounded, " ".join(gaps) or state["question"],
                [state["question"], *queries[:2]], max_chars=limit,
            )
            retained = [item.model_dump() for item in packed]
            trimming = []
            for item in result:
                intervals = sorted((max(item["char_start"], kept["char_start"]), min(item["char_end"], kept["char_end"]))
                                   for kept in retained if kept["char_start"] < item["char_end"] and kept["char_end"] > item["char_start"])
                kept_chars, end = 0, item["char_start"]
                for low, high in intervals:
                    kept_chars += max(0, high - max(low, end))
                    end = max(end, high)
                trimming.append({"source_chunk_id": item["chunk_id"], "char_start": item["char_start"],
                    "char_end": item["char_end"], "retained_ranges": [list(span) for span in intervals],
                    "dropped_chars": len(item["text"]) - kept_chars,
                    "origin": "initial_and_supplemental" if item["chunk_id"] in {row["chunk_id"] for row in evidence} and item["chunk_id"] in {row.chunk_id for row in found}
                              else "initial" if item["chunk_id"] in {row["chunk_id"] for row in evidence} else "supplemental"})
            result = retained
            self._event(state, "retrieval.repacked", {"reason": "supplemental_gap_priority", "max_chars": limit,
                "offered_chars": offered_chars, "context_chars": sum(len(item["text"]) for item in result),
                "trimming": trimming, "packing": packing})
        self._event(state, "retrieval.supplemented", {"round": 1, "gaps": gaps, "queries": queries,
            "diagnostics": diagnostics, "context_chars": sum(len(item["text"]) for item in result), "max_chars": limit})
        # Store the physical retrieval result before advancing the graph. A
        # replay reuses this same round and cannot issue a second supplement.
        self.store.reserve_operation(state["workspace_id"], state["run_id"], "supplemental-result",
                                     fingerprint({"source": state["source_revision"], "queries": queries}), kind="stages", units=0)
        self.store.complete_operation(state["workspace_id"], state["run_id"], "supplemental-result", {"evidence": result})
        return result

    def _check_aspect_coverage(self, state: AgentState, evidence: list[dict], diagnostics: dict) -> dict:
        if len(state["plan"].get("aspects", [])) <= 1:
            meeting = self._assert_source(state)
            self._event(state, "evidence.coverage_check_skipped", {"reason": "single_aspect_request"})
            return {"evidence": [{**item, "workspace_id": state["workspace_id"], "source_revision": meeting["source_revision"]} for item in evidence],
                    "retrieval_diagnostics": diagnostics, "review_required": True,
                    "evidence_gaps": [], "supplemental_retrieval_rounds_used": 0}
        output, usage = self._complete(state, "coverage_check", {
            "question": state["question"], "mode": state["mode"], "aspects": state["plan"].get("aspects", []),
            "evidence": evidence,
        })
        review = CoverageReview.model_validate(output).model_dump()
        gaps = review["missing_aspects"]
        if review["assessment"] != "complete" and not gaps:
            gaps = state["plan"].get("aspects", []) or ["直接支持问题的证据"]
        self._event(state, "evidence.coverage_checked", review)
        if gaps:
            evidence = self._supplement(state, evidence, gaps)
        meeting = self._assert_source(state)
        evidence = [{**item, "workspace_id": state["workspace_id"], "source_revision": meeting["source_revision"]} for item in evidence]
        return {"evidence": evidence, "retrieval_diagnostics": diagnostics, "review_required": True,
                "evidence_gaps": gaps, "supplemental_retrieval_rounds_used": int(bool(gaps)), "usage": usage}

    @staticmethod
    def _direct_evidence(actions: list[dict], evidence: list[dict]) -> list[dict]:
        selected = {cite["chunk_id"] for action in actions for cite in action.get("citations", [])}
        # Field IDs select source units, and the parent IDs below already came
        # from those unit selections through code-owned citation materialization.
        return [item for item in evidence if item["chunk_id"] in selected]

    def _extract_actions(self, state: AgentState, stage: str, payload: dict) -> list[dict]:
        return self._extract_action_result(state, stage, payload)["actions"]

    def _extract_action_result(self, state: AgentState, stage: str, payload: dict) -> dict:
        meeting = self._assert_source(state)
        units = build_evidence_units(payload["evidence"], max_unit_chars=400)
        output, _ = self._complete(state, stage, {**payload, "question": state["question"], "mode": "actions",
            "semantic_contract": "fields-v1", "meeting_date": meeting.get("meeting_date"), "meeting_timezone": meeting.get("meeting_timezone"),
            "evidence_units": units})
        if not isinstance(output, dict) or not isinstance(output.get("actions"), list):
            raise ValueError("extraction requires an explicit successfully parsed actions array")
        parsed = Draft.model_validate({key: value for key, value in output.items() if key in Draft.model_fields})
        if parsed.insufficient_evidence:
            raise ValueError("unsuccessful extraction cannot count as a zero-action window")
        actions = [action.model_dump() for action in parsed.actions]
        by_id = {item["chunk_id"]: item for item in payload["evidence"]}
        unit_by_id = {item["unit_id"]: item for item in units}
        for action in actions:
            normalize_action_due_date(action, meeting.get("meeting_date"), meeting.get("meeting_timezone"))
            for citation in action["citations"]:
                if citation["chunk_id"] not in by_id or citation["quote"] not in by_id[citation["chunk_id"]]["text"]:
                    raise ValueError("extraction citation outside supplied evidence")
                # Historical candidates can be removed from the final draft, so
                # validate their source identity before any disposition applies.
                unit = unit_by_id.get(citation.get("evidence_id"))
                if unit is None or any(citation.get(key) != unit.get(key) for key in (
                    "chunk_id", "quote", "workspace_id", "meeting_id", "source_revision",
                    "char_start", "char_end", "line_start", "line_end",
                )):
                    raise ValueError("extraction citation source identity mismatch")
            if not action.get("item_id"):
                action["item_id"] = "item_" + fingerprint([state["source_revision"], action["title"], action["citations"]])[:24]
        if stage == "reconcile_actions":
            dispositions = output.get("dispositions")
            checked = validate_coalesced_actions(actions, payload.get("candidates", []), payload["evidence"],
                state["source_revision"], dispositions=dispositions, evidence_units=units)
            if checked["unexplained_candidate_ids"]:
                raise UnexplainedCandidates(checked["unexplained_candidate_ids"])
            if checked["errors"]:
                raise InvalidReconciliation(checked["errors"])
            if dispositions is None:
                # Legacy local ModelPorts may retain every identity, but cannot
                # discard anything by merely naming related_item_ids.
                dispositions = [{"candidate_id": item["item_id"], "disposition": "retained",
                    "target_item_id": item["item_id"],
                    "evidence_ids": [cite["evidence_id"] for cite in item["citations"]],
                    "reason": "输入身份完整保留；仍须审核输出字段和历史状态。"}
                    for item in payload.get("candidates", [])]
            return {"actions": actions, "dispositions": dispositions}
        return {"actions": actions, "dispositions": []}

    def _full_scan(self, state: AgentState) -> dict:
        meeting = self._assert_source(state)
        options = state["config_snapshot"]
        windows = plan_windows(meeting["transcript"], state["source_revision"], core_chars=options["scan_window_chars"],
                               overlap_chars=options["scan_overlap_chars"])
        self.store.plan_scan_windows(state["workspace_id"], state["run_id"], windows)
        windows = [{**item["specification"], **{key: value for key, value in item.items() if key != "specification"}}
                   for item in self.store.get_scan_windows(state["workspace_id"], state["run_id"])]
        if len(windows) > options["max_scan_windows"]:
            self._event(state, "scan.incomplete", {"reason": "max_scan_windows", "planned": len(windows)})
            return {"status": "incomplete", "next_step": "end", "terminal_reason": "max_scan_windows", "coverage": coverage(windows, len(meeting["transcript"]))}
        candidates, raw_candidates, all_evidence, empty_windows = [], [], {}, []
        for window in windows:
            evidence = window_evidence(meeting, window)
            all_evidence.update({item["chunk_id"]: item for item in evidence})
            if window["status"] == "extracted":
                actions = window["result"]["actions"]
            else:
                try:
                    actions = self._extract_actions(state, "extract_window", {"window": {key: window[key] for key in ("window_id", "core_start", "core_end", "context_start", "context_end", "source_revision", "input_fingerprint")},
                        "evidence": evidence, "previous_candidates": [
                            {key: item.get(key) for key in ("item_id", "title", "owner", "semantic_status", "condition")}
                            for item in candidates]})
                    self.store.save_scan_window(state["workspace_id"], state["run_id"], window["window_id"],
                                                "extracted", result={"actions": actions})
                    window["status"] = "extracted"
                    self._event(state, "scan.window_completed", {"window_id": window["window_id"], "candidate_count": len(actions)})
                except BaseException:
                    self.store.save_scan_window(state["workspace_id"], state["run_id"], window["window_id"],
                                                "failed", error="EXTRACTION_FAILED")
                    raise
            raw_candidates.extend(actions)
            if not actions:
                empty_windows.append({"window": window, "evidence": evidence})
            normalized = normalize_scan_candidates(raw_candidates, list(all_evidence.values()), state["source_revision"])
            candidates = normalized["candidates"]
            if len(candidates) > min(options["max_scan_candidates"], 256):
                return {"status": "incomplete", "next_step": "end", "terminal_reason": "max_scan_candidates",
                        "coverage": coverage(windows, len(meeting["transcript"])), "candidate_preview": candidates}
        report = coverage(windows, len(meeting["transcript"]))
        report.update(reconciliation_complete=False, review_complete=False, candidate_count=len(candidates))
        self._event(state, "scan.candidate_identities", {
            "raw_count": len(raw_candidates), "candidate_count": len(candidates),
            "aliases": normalized["aliases"] if raw_candidates else {},
            "conflicts": normalized["conflicts"] if raw_candidates else [],
            "ambiguous_ids": normalized["ambiguous_ids"] if raw_candidates else {},
        })

        def stop_unexplained(error):
            # Preserve the input ledger and parsed output in their durable stage
            # records. Never infer an ID mapping or retry outside shared bounds.
            report.update(reconciliation_complete=False, review_complete=False,
                          missing_candidate_ids=error.item_ids)
            self._event(state, "scan.reconciliation_incomplete", {"missing_candidate_ids": error.item_ids})
            return {"status": "needs_review", "next_step": "end",
                    "terminal_reason": "unexplained_candidate_loss", "coverage": report,
                    "candidate_preview": candidates, "evidence": list(all_evidence.values()),
                    "validation_errors": ["reconciliation.unexplained_candidate_loss"]}

        evidence = list(all_evidence.values())
        groups = candidate_groups(candidates, evidence, state["source_revision"])
        batches, batch = [], []
        for group in groups:
            # One commitment can have several window occurrences. Bound the
            # candidate input separately from the final action review limit.
            if len(group) > min(options["max_scan_candidates"], options["review_batch_size"] * 4):
                return {"status": "incomplete", "next_step": "end", "terminal_reason": "related_group_exceeds_batch_limit",
                        "coverage": report, "candidate_preview": candidates, "evidence": list(all_evidence.values())}
            if batch and len(batch) + len(group) > options["review_batch_size"]:
                batches.append(batch)
                batch = []
            batch.extend(group)
        if batch:
            batches.append(batch)
        records = []
        for index, items in enumerate(batches):
            direct = self._direct_evidence(items, evidence)
            try:
                result = self._extract_action_result(state, "reconcile_actions", {"batch_index": index,
                    "candidates": items, "evidence": direct})
            except UnexplainedCandidates as error:
                return stop_unexplained(error)
            except InvalidReconciliation as error:
                return {"status": "needs_review", "next_step": "end", "terminal_reason": "invalid_reconciliation",
                    "coverage": report, "candidate_preview": candidates, "evidence": evidence,
                    "validation_errors": ["reconciliation." + code for code in error.errors]}
            records.append({"candidates": items, "evidence": direct, **result})
            self._event(state, "scan.reconciled", {"batch_index": index, "candidate_count": len(items),
                "result_count": len(result["actions"]), "dispositions": result["dispositions"]})
        # An explicit parsed empty extraction proves processing, not semantic
        # completeness. Review those source windows too, within the same budget.
        records.extend({"candidates": [], "actions": [], "dispositions": [],
            "evidence": item["evidence"], "coverage_window": {key: item["window"][key]
                for key in ("window_id", "core_start", "core_end", "context_start", "context_end")}}
            for item in empty_windows)
        report["reconciliation_complete"] = True

        def publishable(actions):
            return [item for item in actions if item.get("semantic_status", "confirmed") not in {"cancelled", "superseded", "proposed"}]

        draft = {"answer": [], "actions": [], "uncertainties": [], "insufficient_evidence": False}
        # One shared repair round covers a fixed list of failing batches. Neither
        # hard validation nor semantic review receives a second content retry.
        for round_index in range(2):
            failures, completion_errors = [], []
            final_actions = [item for record in records for item in publishable(record["actions"])]
            if len(final_actions) > 256:
                return {"status": "incomplete", "next_step": "end", "terminal_reason": "max_publish_actions", "coverage": report}
            for index, record in enumerate(records):
                actions, direct = publishable(record["actions"]), record["evidence"]
                if len(actions) > options["review_batch_size"]:
                    return {"status": "incomplete", "next_step": "end", "terminal_reason": "related_group_exceeds_batch_limit",
                        "coverage": report, "candidate_preview": candidates, "evidence": evidence}
                local_state = {**state, "evidence": direct}
                local_draft = {**draft, "actions": actions}
                errors = validate_draft(local_draft, direct, mode="actions", **self._validation_options(local_state))
                if not actions:
                    # The ledger accounts for every removed candidate, but only
                    # semantic review can establish that removing all is valid.
                    errors = [error for error in errors if error != "draft.empty_without_abstention"]
                blocking = [error for error in errors if not is_human_completable_error(error)]
                completion_errors.extend(error for error in errors if is_human_completable_error(error))
                if blocking:
                    failures.append((index, blocking, None))
                    continue
                review_payload = {"batch_index": index, "repair_round": round_index,
                    "question": state["question"], "mode": "actions", "draft": local_draft, "evidence": direct,
                    "semantic_contract": "fields-v1", "meeting_date": meeting.get("meeting_date"),
                    "meeting_timezone": meeting.get("meeting_timezone"),
                    "reconciliation_candidates": record["candidates"],
                    "reconciliation_actions": record["actions"], "dispositions": record["dispositions"],
                    "evidence_units": build_evidence_units(direct, max_unit_chars=400)}
                if record.get("coverage_window"):
                    window = record["coverage_window"]
                    review_payload["coverage_window"] = window
                    review_payload["covered_actions"] = [item for item in final_actions if any(
                        citation.get("char_start", 0) < window["context_end"]
                        and citation.get("char_end", 0) > window["context_start"]
                        for citation in item["citations"])]
                output, _ = self._action_review(state, review_payload)
                validate_action_review(output, review_payload)
                review = {key: output[key] for key in CoverageReview.model_fields if key in output}
                parsed = CoverageReview.model_validate(review).model_dump()
                if parsed["assessment"] != "complete" or parsed["missing_aspects"] or output.get("issues"):
                    failures.append((index, ["semantic_review_incomplete"], output))
            if not failures:
                report["review_complete"] = True
                self._event(state, "scan.complete", report)
                return {"draft": {**draft, "actions": final_actions}, "evidence": evidence, "coverage": report,
                        "repair_count": round_index, "validation_errors": completion_errors,
                        "status": "running" if final_actions else "completed", "next_step": "proposal" if final_actions else "end"}
            # A detected extraction omission has no input candidate identity to
            # reconcile. Keep that failure visible; do not invent an output ID
            # or declare success from an empty, vacuously complete ledger.
            if round_index or any(records[index].get("coverage_window") for index, _, _ in failures) or not self._claim_repair(state):
                return {"draft": {**draft, "actions": final_actions}, "evidence": evidence, "coverage": report,
                        "repair_count": round_index, "validation_errors": [error for _, errors, _ in failures for error in errors],
                        "candidate_preview": candidates,
                        "status": "needs_review", "next_step": "end"}
            for index, errors, review in failures:
                record = records[index]
                try:
                    result = self._extract_action_result(state, "reconcile_actions", {"batch_index": index,
                        "repair_round": 1, "candidates": record["candidates"], "errors": errors,
                        "previous_actions": record["actions"], "previous_dispositions": record["dispositions"],
                        "review": review, "evidence": record["evidence"]})
                except UnexplainedCandidates as error:
                    return stop_unexplained(error)
                except InvalidReconciliation as error:
                    report["reconciliation_complete"] = False
                    return {"status": "needs_review", "next_step": "end", "terminal_reason": "invalid_reconciliation",
                        "coverage": report, "candidate_preview": candidates, "evidence": evidence,
                        "validation_errors": ["reconciliation." + code for code in error.errors]}
                record.update(result)
        raise AssertionError("bounded repair loop exhausted")

    def _plan(self, state: AgentState) -> dict:
        if state.get("task_type") == "full_actions":
            return {"plan": {"queries": [state["question"][:300]], "aspects": [], "rationale": "Deterministic full-source scan"}}
        output, usage = self._complete(state, "plan", {
            "question": state["question"], "mode": state["mode"],
        })
        return {"plan": Plan.model_validate(output).model_dump(), "usage": usage}

    def _retrieve(self, state: AgentState) -> dict:
        if state.get("refactor"):
            self._assert_source(state)
        context_limit = state["config_snapshot"]["max_context_chars"] if state.get("refactor") else self.max_context_chars
        chunks = self.store.get_chunks(state["workspace_id"], state["meeting_id"])
        filters = state.get("retrieval_filters")
        if self.retriever is None and filters is not None:
            from meeting_agent.config import Settings
            from meeting_agent.hybrid_retrieval import RetrievalService

            retriever = RetrievalService(Settings(_env_file=None))
            try:
                evidence, diagnostics = retriever.retrieve(
                    state["workspace_id"], state["meeting_id"], chunks, state["question"],
                    state["plan"]["queries"], max_chars=context_limit, filters=filters,
                )
            finally:
                retriever.close()
        elif self.retriever is None:
            evidence, diagnostics = retrieve_for_question(
                chunks, state["question"], state["plan"]["queries"], max_chars=context_limit,
            )
        else:
            options = {"filters": filters} if filters is not None else {}
            settings = getattr(self.retriever, "settings", None)
            if (getattr(settings, "retrieval_pipeline", "standard") == "aspect"
                    or getattr(settings, "context_packing", "parent") == "coverage"):
                options["aspects"] = state["plan"].get("aspects", [])
            evidence, diagnostics = self.retriever.retrieve(
                state["workspace_id"], state["meeting_id"], chunks, state["question"],
                state["plan"]["queries"], max_chars=context_limit, **options,
            )
        self._event(state, "retrieval.selected", diagnostics)
        if state.get("refactor"):
            return self._check_aspect_coverage(state, [chunk.model_dump() for chunk in evidence], diagnostics)
        multi_part_explanation = (state["mode"] == "qa"
            and len(state["plan"].get("aspects", [])) > 1
            and re.search(r"\b(?:why|explain|reason)\b|为什么|原因|理由|解释",
                          state["question"], flags=re.IGNORECASE) is not None)
        return {"evidence": [chunk.model_dump() for chunk in evidence],
                "retrieval_diagnostics": diagnostics,
                "review_required": (getattr(self.model, "review_all_replies", False)
                                    or sum(len(chunk.text) for chunk in chunks) > context_limit
                                    or multi_part_explanation)}

    def _draft(self, state: AgentState) -> dict:
        if not state.get("evidence"):
            update = {"draft": Draft(
                insufficient_evidence=True,
                uncertainties=["未检索到足够证据，请补充原文或更具体的问题。"],
            ).model_dump()}
            if getattr(self.model, "uses_evidence_units", False):
                update["response"] = ResponseInfo(kind="abstain", missing_information=["缺少问题所需的原文证据"]).model_dump()
            return update
        payload = {
            "question": state["question"], "mode": state["mode"],
            "evidence": state["evidence"], "errors": state.get("validation_errors", []),
            "aspects": state["plan"].get("aspects", []),
            "previous_draft": state.get("draft"),
            **({"semantic_contract": "fields-v1", "meeting_date": self._assert_source(state).get("meeting_date"),
                "meeting_timezone": self._assert_source(state).get("meeting_timezone")} if state.get("refactor") else {}),
        }
        units = None
        if getattr(self.model, "uses_evidence_units", False):
            payload["request_context"] = {"conversation_history_available": False}
            units = build_evidence_units(state["evidence"], max_unit_chars=400)
            payload["evidence_units"] = units
            payload["previous_response"] = state.get("response")
            previous_kind = (state.get("response") or {}).get("kind")
            if previous_kind in {"abstain", "clarify"}:
                payload["required_response_kind"] = previous_kind
        output, usage = self._complete(state, "draft", payload)
        output = dict(output)
        reply = output.pop("response", None)
        selection = output.pop("citation_selection", None)
        if units is not None and reply is None:
            raise ValueError("evidence-unit generation requires an explicit response contract")
        if reply is not None:
            reply = ResponseInfo.model_validate(reply).model_dump()
        draft = Draft.model_validate(output).model_dump()
        if state.get("refactor"):
            meeting = self._assert_source(state)
            for action in draft["actions"]:
                normalize_action_due_date(action, meeting.get("meeting_date"), meeting.get("meeting_timezone"))
                action["item_id"] = action.get("item_id") or "item_" + fingerprint([state["source_revision"], action["title"], action["citations"]])[:24]
        record = {
            "attempt": state.get("repair_count", 0) + 1, "draft": draft,
            "validation_errors": [], "coverage_review": None,
        }
        extra = {}
        if reply is not None:
            record["response"] = reply
            record["citation_selection"] = selection
            extra.update(response=reply, citation_selection=selection)
        if units is not None:
            extra["evidence_units"] = units
        history = [*state.get("draft_history", []), record][-2:]
        return {"draft": draft, "usage": usage, "draft_history": history, "coverage_review": {}, **extra}

    @staticmethod
    def _audit_history(state: AgentState, **fields) -> list[dict]:
        history = list(state.get("draft_history", []))
        if history:
            history[-1] = {**history[-1], **fields}
        return history

    def _validate(self, state: AgentState) -> dict:
        response_kind = (state.get("response") or {}).get("kind")
        errors = validate_draft(state["draft"], state.get("evidence", []), mode=state["mode"],
                                response_kind=response_kind, **self._validation_options(state))
        history = self._audit_history(state, validation_errors=errors)
        self._event(state, "validation.checked", {
            "attempt": state.get("repair_count", 0) + 1, "errors": errors,
        })
        blocking = [error for error in errors if not (
            state.get("refactor") and state["mode"] == "actions" and is_human_completable_error(error)
        )]
        if blocking:
            if state.get("refactor") and any(any(code in error for code in ("chunk_not_in_context", "quote_not_verbatim", "source_identity", "source_revision", "source_coordinates", "evidence_id_unknown")) for error in errors):
                return {"validation_errors": errors, "status": "needs_review", "next_step": "end", "draft_history": history}
            if state.get("repair_count", 0) < 1 and self._claim_repair(state):
                return {"validation_errors": errors, "repair_count": 1, "next_step": "repair",
                        "draft_history": history}
            return {"validation_errors": errors, "status": "needs_review", "next_step": "end",
                    "draft_history": history}
        if (state.get("review_required") and state.get("evidence")
                and state.get("reviewed_attempt", -1) != state.get("repair_count", 0)):
            return {"validation_errors": errors, "next_step": "review", "draft_history": history}
        if state["draft"]["insufficient_evidence"]:
            status, next_step = "insufficient_evidence", "end"
        elif state["mode"] == "actions" and state["draft"]["actions"]:
            status, next_step = "running", "proposal"
        else:
            status, next_step = "completed", "end"
        return {"validation_errors": errors, "status": status, "next_step": next_step,
                "draft_history": history}

    def _action_review(self, state: AgentState, payload: dict) -> tuple[dict, list]:
        from meeting_agent.specialist_review import run_specialist_review

        output, audit = run_specialist_review(payload,
            lambda stage, body: self._complete(state, stage, body),
            enabled=bool(state.get("config_snapshot", {}).get("specialist_review_enabled")))
        if audit.get("triggered"):
            self._event(state, "specialist.review", audit)
        if output is None:
            return self._complete(state, "review_batch", payload)
        return output, state.get("usage", [])

    def _review(self, state: AgentState) -> dict:
        contract = getattr(self.model, "review_contract", "issues-v1")
        payload = {
            "question": state["question"], "mode": state["mode"],
            "aspects": state["plan"].get("aspects", []),
            "evidence": state["evidence"], "draft": state["draft"],
            **({"response": state["response"]} if state.get("response") is not None else {}),
            **({"review_contract": contract} if getattr(self.model, "uses_evidence_units", False) else {}),
            **({"request_context": {"conversation_history_available": False}}
               if getattr(self.model, "uses_evidence_units", False) else {}),
        }
        if state.get("refactor"):
            meeting = self._assert_source(state)
            payload.update(semantic_contract="fields-v1", meeting_date=meeting.get("meeting_date"),
                           meeting_timezone=meeting.get("meeting_timezone"))
        review_stage = "review_batch" if state.get("refactor") and state["mode"] == "actions" else "review"
        if review_stage == "review_batch":
            payload["evidence_units"] = build_evidence_units(state["evidence"], max_unit_chars=400)
            payload["semantic_contract"] = "fields-v1"
            contract = "issues-v1"
        output, usage = (self._action_review(state, payload) if review_stage == "review_batch"
                         else self._complete(state, review_stage, payload))
        if review_stage == "review_batch":
            validate_action_review(output, payload)
        output = dict(output)
        raw_issues = output.pop("issues", None)
        review = CoverageReview.model_validate(output).model_dump()
        issue_type = AnchoredReviewIssue if contract == "anchored-issues-v2" else ReviewIssue
        issues = [issue_type.model_validate(item).model_dump() for item in (raw_issues or [])]
        if contract == "anchored-issues-v2":
            validate_review_anchors({**review, "issues": issues}, payload)
        for issue in issues:
            for key, group in [("claim_index", "answer"), ("action_index", "actions")]:
                if issue[key] is not None and issue[key] >= len(state["draft"].get(group, [])):
                    raise ValueError("review issue points outside the reviewed draft")
        if raw_issues is not None:
            review["issues"] = issues
        if issues and review["assessment"] == "complete":
            review["assessment"] = "incomplete"
        self._event(state, "coverage.checked", {
            "attempt": state.get("repair_count", 0) + 1, **review,
        })
        update = {"usage": usage, "coverage_review": review,
                  "reviewed_attempt": state.get("repair_count", 0),
                  "draft_history": self._audit_history(state, coverage_review=review)}
        if not issues and ((review["assessment"] == "complete" and not review["missing_aspects"])
                           or (review["assessment"] == "insufficient" and state["draft"]["insufficient_evidence"])):
            return update | {"next_step": "validated"}
        errors = [f"coverage.{review['assessment']}", *review["missing_aspects"],
                  *(f"review.{issue['code']}: {issue['detail']}" for issue in issues)]
        if state.get("refactor"):
            if any(issue.get("error_type") == "source_or_scope_error" for issue in issues):
                return update | {"validation_errors": errors, "status": "needs_review", "next_step": "end"}
            gaps = review["missing_aspects"] or [issue["detail"] for issue in issues if issue.get("error_type") in {"evidence_gap", "contradiction"}]
            if gaps and not state.get("supplemental_retrieval_rounds_used", 0) and state.get("repair_count", 0) < 1:
                if self._claim_repair(state):
                    evidence = self._supplement(state, state["evidence"], gaps)
                    return update | {"validation_errors": errors, "evidence": evidence, "evidence_gaps": gaps,
                                     "supplemental_retrieval_rounds_used": 1, "repair_count": 1, "next_step": "repair"}
        # The model reviewer is a fallible quality check, not an authorization source.
        # Missing source evidence cannot be repaired by inventing another answer.
        if review["assessment"] == "insufficient" or state.get("repair_count", 0) >= 1:
            return update | {"validation_errors": errors, "status": "needs_review", "next_step": "end"}
        if not self._claim_repair(state):
            return update | {"validation_errors": errors, "status": "needs_review", "next_step": "end"}
        return update | {"validation_errors": errors, "repair_count": 1, "next_step": "repair"}

    def _proposal(self, state: AgentState) -> dict:
        if state.get("refactor"):
            if state.get("task_type") == "full_actions" and not all(state.get("coverage", {}).get(key) for key in ("scan_complete", "reconciliation_complete", "review_complete")):
                raise Conflict("incomplete source scan cannot be approved")
            self.store.register_run_evidence(state["workspace_id"], state["run_id"], state.get("evidence", []),
                                             build_evidence_units(state.get("evidence", []), max_unit_chars=400))
            proposal = self.store.save_versioned_proposal(state["workspace_id"], state["run_id"], state["draft"]["actions"], allow_review=True)
            return {"proposal_hash": proposal["proposal_hash"], "status": proposal["status"]}
        proposal = self.store.save_proposal(
            state["workspace_id"], state["run_id"], state["draft"]["actions"],
        )
        return {"proposal_hash": proposal["proposal_hash"], "status": "awaiting_approval"}

    def _approval(self, state: AgentState) -> dict:
        proposal = self.store.get_proposal(state["workspace_id"], state["run_id"])
        if not proposal or (not state.get("refactor") and proposal["proposal_hash"] != state["proposal_hash"]):
            raise Conflict("proposal checkpoint mismatch")
        if proposal["status"] in {"pending", "awaiting_approval", "needs_review"}:
            interrupt({
                "run_id": state["run_id"], "proposal_hash": proposal["proposal_hash"],
                "actions": proposal["actions"], "limitations": GROUNDING_LIMITATIONS,
                "review_issues": proposal.get("review_issues", []),
            })
            # A resume value alone cannot grant authority; only the business DB can.
            proposal = self.store.get_proposal(state["workspace_id"], state["run_id"])
        if proposal["status"] in {"approved", "executed"}:
            return {"decision": "approve", "status": "running", "proposal_hash": proposal["proposal_hash"]}
        if proposal["status"] == "rejected":
            return {"decision": "reject", "status": "rejected"}
        raise Conflict("a durable approval decision is required")

    def _execute(self, state: AgentState) -> dict:
        if state.get("refactor"):
            proposal = self.store.get_proposal(state["workspace_id"], state["run_id"])
            if not proposal or proposal["status"] not in {"approved", "executed"}:
                raise Conflict("current artifact has no executable approval")
            tasks = self.store.execute_proposal(state["workspace_id"], state["run_id"], proposal["proposal_hash"],
                                                revision=proposal.get("revision"), actor_id=self._active_actor)
            ambiguous = any(task.get("status") == "possible_duplicate" for task in tasks)
            return {"tasks": tasks, "proposal_hash": proposal["proposal_hash"],
                    "status": "needs_review" if ambiguous else "completed",
                    **({"terminal_reason": "possible_duplicate"} if ambiguous else {})}
        tasks = self.store.execute_proposal(
            state["workspace_id"], state["run_id"], state["proposal_hash"],
        )
        return {"tasks": tasks, "status": "completed"}

    def _public_result(self, state: dict, workspace_id: str, run_id: str) -> dict:
        keys = [
            "plan", "evidence", "draft", "validation_errors", "repair_count",
            "proposal_hash", "decision", "tasks",
            "retrieval_diagnostics", "coverage_review", "draft_history", "review_required",
            "response", "citation_selection", "evidence_units", "task_type", "coverage",
            "evidence_gaps", "source_revision", "terminal_reason", "candidate_preview",
            "human_review_resolution",
        ]
        result = {key: state[key] for key in keys if key in state}
        # Events survive a crash between model completion and graph checkpointing.
        result["usage"] = [
            event["data"] for event in self.store.list_events(workspace_id, run_id)
            if event["event"] == "model.usage"
        ]
        result["limitations"] = list(GROUNDING_LIMITATIONS)
        specialist_reviews = [event["data"] for event in self.store.list_events(workspace_id, run_id)
                              if event["event"] == "specialist.review"]
        if specialist_reviews:
            result["specialist_reviews"] = specialist_reviews
        if state.get("refactor"):
            durable = self.store.get_refactor_run(workspace_id, run_id)
            result["budget"] = durable["budget"]
            result["budget_accounting"] = "Conservative pre-call reservations; characters are not tokens, processing time excludes approval waits, unknown crashed attempts are not refunded."
            if durable["windows"]:
                meeting = self.store.get_meeting(workspace_id, state["meeting_id"])
                result["coverage"] = {"reconciliation_complete": False, "review_complete": False, **state.get("coverage", {}), **coverage([{**item["specification"], "status": item["status"]} for item in durable["windows"]], len(meeting["transcript"]))}
            proposal = self.store.get_proposal(workspace_id, run_id)
            if proposal:
                result["proposal_hash"] = proposal["proposal_hash"]
                result["proposal_revision"] = proposal.get("revision")
                result["current_proposal"] = proposal
                result["proposal_status"] = proposal["status"]
                result["can_request_approval"] = proposal["status"] == "awaiting_approval"
                result["can_edit_proposal"] = proposal["status"] in {"needs_review", "awaiting_approval"}
                result["draft_is_current_proposal"] = (state.get("draft", {}).get("actions") == proposal["actions"])
            else:
                result["can_request_approval"] = False
                result["can_edit_proposal"] = False
                if state.get("mode") == "actions" and state.get("status") in {"needs_review", "incomplete"}:
                    actions = handoff_actions(state)
                    complete_scan = state.get("task_type") != "full_actions" or result.get("coverage", {}).get("scan_complete", False)
                    can_resolve = bool(actions) and complete_scan and state.get("status") == "needs_review"
                    evidence = state.get("evidence", [])
                    self.store.register_run_evidence(workspace_id, run_id, evidence,
                                                    build_evidence_units(evidence, max_unit_chars=400))
                    result["review_packet"] = self.store.save_review_packet(workspace_id, run_id, {
                        "source_revision": state["source_revision"], "actions": actions,
                        "issues": state.get("validation_errors", []), "evidence": evidence,
                        "coverage": result.get("coverage", {}), "can_resolve": can_resolve,
                        "blocked_reason": None if can_resolve else "source_scan_incomplete" if not complete_scan else "no_resolvable_candidates",
                    })
            if proposal:
                try:
                    result["review_packet"] = self.store.get_review_packet(workspace_id, run_id)
                except NotFound:
                    pass
        return result

    def _sync(self, workspace_id: str, run_id: str) -> dict:
        run = self.store.get_run(workspace_id, run_id)
        snapshot = self.graph.get_state(self._config(workspace_id, run_id))
        if not snapshot.values:
            return run
        state = snapshot.values
        # Recover the business-commit/checkpoint gap after a manual resolution.
        # Restoring the approval edge performs no model call or task execution.
        try:
            packet = self.store.get_review_packet(workspace_id, run_id)
        except NotFound:
            packet = None
        if packet and packet["status"] == "resolved" and not state.get("human_review_resolution"):
            proposal = self.store.get_proposal(workspace_id, run_id)
            if proposal and proposal["status"] in {"awaiting_approval", "needs_review", "no_actions"}:
                self.graph.update_state(self._config(workspace_id, run_id), {
                    "draft": {"answer": [], "actions": proposal["actions"], "uncertainties": [], "insufficient_evidence": False},
                    "human_review_resolution": packet["resolution"], "proposal_hash": proposal["proposal_hash"],
                    "status": "completed" if proposal["status"] == "no_actions" else proposal["status"],
                    "next_step": "end" if proposal["status"] == "no_actions" else "approval",
                }, as_node="human_review")
                snapshot = self.graph.get_state(self._config(workspace_id, run_id))
                state = snapshot.values
        result = self._public_result(state, workspace_id, run_id)
        interrupted = any(task.interrupts for task in snapshot.tasks)
        if result.get("proposal_status") == "cancelled":
            status, error = "cancelled", None
        elif state.get("human_review_resolution") and result.get("proposal_status") in {"awaiting_approval", "needs_review"}:
            status, error = result["proposal_status"], None
        elif run["status"] in {"budget_exhausted", "incomplete", "cancelled", "needs_migration"}:
            status, error = run["status"], run.get("error")
        elif not snapshot.next:
            status = state.get("status", "completed")
            error = None
        elif interrupted:
            status, error = ("needs_review" if result.get("proposal_status") == "needs_review" else "awaiting_approval"), None
        elif run["status"] == "failed":
            status, error = "failed", run["error"]
        else:
            status, error = "running", None
        if run["status"] != status or run.get("result") != result or run.get("error") != error:
            self.store.update_run(workspace_id, run_id, status=status, result=result, error=error)
        return self.store.get_run(workspace_id, run_id)

    def _drive(self, run: dict, graph_input: Any) -> dict:
        workspace_id, run_id = run["workspace_id"], run["run_id"]
        self.store.update_run(workspace_id, run_id, status="running", error=None)
        try:
            # The next node may commit a task and the process may die
            # immediately afterwards. Persist its incoming checkpoint first.
            self.graph.invoke(graph_input, config=self._config(workspace_id, run_id),
                              durability="sync")
        except Exception as exc:
            snapshot = self.graph.get_state(self._config(workspace_id, run_id))
            exhausted = isinstance(exc, BudgetExhausted)
            error = {"code": "BUDGET_EXHAUSTED" if exhausted else "WORKFLOW_EXECUTION_FAILED", "retryable": not exhausted}
            self.store.update_run(
                workspace_id, run_id, status="budget_exhausted" if exhausted else "failed", error=error,
                result=self._public_result(snapshot.values, workspace_id, run_id),
            )
            self.store.append_event(workspace_id, run_id, "run.failed", error)
            return self.store.get_run(workspace_id, run_id)
        return self._sync(workspace_id, run_id)

    def start(self, workspace_id: str, request: RunRequest) -> dict:
        with self._locked():
            intent = bool(self.refactor_enabled or getattr(request, "task_type", None) or getattr(request, "scope", "auto") != "auto")
            run, created = self.store.create_run(workspace_id, request, **({"refactor_intent": True} if intent else {}))
            if not created:
                return self._sync(workspace_id, run["run_id"])
            try:
                run = self._initialize_refactor(run, request)
            except Exception as exc:
                self.store.update_run(workspace_id, run["run_id"], status="needs_migration", error={"code": getattr(exc, "code", "RUN_CONTRACT_INITIALIZATION_FAILED"), "retryable": False})
                raise
            self.store.append_event(workspace_id, run["run_id"], "run.created", {"mode": request.mode})
            return self._drive(run, self._initial(run))

    def get(self, workspace_id: str, run_id: str) -> dict:
        with self._locked():
            return self._sync(workspace_id, run_id)

    def resume(self, workspace_id: str, run_id: str, approval: ApprovalRequest, *, actor_id: str = "local-cli") -> dict:
        with self._locked():
            self._active_actor = actor_id
            run = self._sync(workspace_id, run_id)
            proposal = self.store.get_proposal(workspace_id, run_id)
            if not proposal:
                raise Conflict("run has no reviewable proposal")
            # Commit the decision before executing any graph node. Repeating this
            # exact approval is safe after interruption or process loss.
            self.store.decide_proposal(
                workspace_id, run_id, approval.proposal_hash, approval.decision,
                **({"actor_id": actor_id, "revision": getattr(approval, "revision", None)} if run.get("workflow_version") else {}),
            )
            if run["status"] in {"completed", "rejected"}:
                return run
            self.store.append_event(workspace_id, run_id, "approval.decided", {
                "decision": approval.decision, "proposal_hash": approval.proposal_hash,
            })
            snapshot = self.graph.get_state(self._config(workspace_id, run_id))
            graph_input = Command(resume=approval.model_dump()) if any(
                task.interrupts for task in snapshot.tasks
            ) else None
            return self._drive(run, graph_input)

    def retry(self, workspace_id: str, run_id: str, *, actor_id: str = "local-cli") -> dict:
        with self._locked():
            self._active_actor = actor_id
            run = self._sync(workspace_id, run_id)
            if ((run.get("refactor_intent") and not run.get("workflow_version"))
                    or (run.get("workflow_version") and run.get("workflow_version") != "reliability-v1")
                    or run.get("state_schema_version", 2) != 2):
                return self.store.update_run(workspace_id, run_id, status="needs_migration",
                    error={"code": "RUN_CONTRACT_INCOMPLETE_OR_UNSUPPORTED", "retryable": False})
            if run["status"] in {"completed", "rejected", "needs_review", "insufficient_evidence", "budget_exhausted", "incomplete", "cancelled", "needs_migration"}:
                return run
            snapshot = self.graph.get_state(self._config(workspace_id, run_id))
            if not snapshot.values:
                graph_input = self._initial(run)
            elif any(task.interrupts for task in snapshot.tasks):
                proposal = self.store.get_proposal(workspace_id, run_id)
                if not proposal or proposal["status"] in {"pending", "awaiting_approval", "needs_review"}:
                    return run
                decision = "reject" if proposal["status"] == "rejected" else "approve"
                graph_input = Command(resume={
                    "decision": decision, "proposal_hash": proposal["proposal_hash"],
                })
            else:
                graph_input = None
            self.store.append_event(workspace_id, run_id, "run.retry", {})
            return self._drive(run, graph_input)

    def edit_proposal(self, workspace_id: str, run_id: str, request, *, actor_id: str = "local-cli") -> dict:
        with self._locked():
            proposal = self.store.edit_proposal(workspace_id, run_id, **request.model_dump(), actor_id=actor_id)
            # An idempotent replay may return a superseded/executed/cancelled
            # revision. Project the durable current proposal instead of resetting
            # a terminal run back to awaiting approval.
            self._sync(workspace_id, run_id)
            return proposal

    def resolve_review_packet(self, workspace_id: str, run_id: str, request, *, actor_id: str = "local-cli") -> dict:
        with self._locked():
            run = self._sync(workspace_id, run_id)
            snapshot = self.graph.get_state(self._config(workspace_id, run_id))
            if not run.get("workflow_version") or not snapshot.values:
                raise Conflict("review resolution requires a versioned run", "review_packet_not_resolvable")
            self._assert_source(snapshot.values)
            proposal = self.store.resolve_review_packet(workspace_id, run_id, request, actor_id)
            self._sync(workspace_id, run_id)
            return proposal

    def cancel(self, workspace_id: str, run_id: str, request, *, actor_id: str = "local-cli") -> dict:
        with self._locked():
            proposal = self.store.cancel_proposal(workspace_id, run_id, **request.model_dump(), actor_id=actor_id)
            self.store.update_run(workspace_id, run_id, status="cancelled", error=None)
            return proposal

    def close(self):
        with self._thread_lock:
            if self._closed:
                return
            with self._locked():
                self._connection.close()
                self._closed = True
