"""Durable, evidence-grounded LangGraph workflow with local human approval.

The checkpoint and business database deliberately have separate transactions.
Business writes must be replay-safe; get() repairs a missed final run projection
from its checkpoint. flock serializes graph operations across local processes.
This is a single-machine MVP, not a distributed locking protocol.
"""

import fcntl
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

from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.hybrid_retrieval import RetrieverPort
from meeting_agent.provider import ModelPort
from meeting_agent.retrieval import retrieve_for_question
from meeting_agent.review_anchors import validate_review_anchors
from meeting_agent.schemas import (
    AnchoredReviewIssue,
    ApprovalRequest,
    CoverageReview,
    Draft,
    Plan,
    ResponseInfo,
    ReviewIssue,
    RunRequest,
)
from meeting_agent.storage import Conflict, Store
from meeting_agent.validation import GROUNDING_LIMITATIONS, validate_draft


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
    review_required: bool
    reviewed_attempt: int
    coverage_review: dict
    draft_history: list[dict]
    response: dict
    citation_selection: dict
    evidence_units: list[dict]


class NodeExecutionError(RuntimeError):
    """A safe exception: raw provider/storage messages never reach checkpoints."""


class Workflow:
    def __init__(
        self,
        store: Store,
        model: ModelPort,
        checkpoint_path: str | Path,
        *,
        max_context_chars: int = 6000,
        retriever: RetrieverPort | None = None,
    ):
        if max_context_chars < 1:
            raise ValueError("max_context_chars must be positive")
        self.store = store
        self.model = model
        self.max_context_chars = max_context_chars
        self.retriever = retriever
        self.checkpoint_path = Path(checkpoint_path).expanduser().resolve()
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.checkpoint_path.with_suffix(self.checkpoint_path.suffix + ".lock")
        self._thread_lock = threading.RLock()
        self._closed = False
        self._connection = sqlite3.connect(str(self.checkpoint_path), check_same_thread=False)
        self._connection.execute("PRAGMA busy_timeout=30000")
        self._checkpointer = SqliteSaver(self._connection)
        graph = StateGraph(AgentState)
        for name in ["plan", "retrieve", "draft", "validate", "review", "proposal", "approval", "execute"]:
            graph.add_node(name, self._guard(name, getattr(self, f"_{name}")))
        graph.add_edge(START, "plan")
        graph.add_edge("plan", "retrieve")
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
        } | {"status": "running", "usage": [], "repair_count": 0, "validation_errors": []}

    def _event(self, state: AgentState, event: str, data: dict):
        self.store.append_event(state["workspace_id"], state["run_id"], event, data)

    @staticmethod
    def _safe_usage(raw: dict) -> dict:
        # Unknown network usage stays unknown; it is never presented as zero cost.
        numeric = {
            "input_tokens", "output_tokens", "latency_ms", "requests", "schema_retries",
            "transport_retries", "total_tokens", "cache_read_input_tokens",
            "truncation_retries",
        }
        safe: dict[str, Any] = {}
        for key in numeric:
            if isinstance(raw.get(key), (int, float)) and not isinstance(raw[key], bool):
                safe[key] = raw[key]
        for key in ["provider", "model", "prompt_version"]:
            if isinstance(raw.get(key), str):
                safe[key] = raw[key][:200]
        for key in ["configured_thinking", "effective_thinking"]:
            if raw.get(key) in {"enabled", "disabled"}:
                safe[key] = raw[key]
        if raw.get("recovery_mode") in {"none", "non_thinking_compact"}:
            safe["recovery_mode"] = raw["recovery_mode"]
        for key in ["fake", "unknown_usage"]:
            if isinstance(raw.get(key), bool):
                safe[key] = raw[key]
        if isinstance(raw.get("finish_reasons"), list):
            safe["finish_reasons"] = [reason for reason in raw["finish_reasons"]
                                      if reason in {"stop", "length", "tool_calls", "content_filter", "insufficient_system_resource"}]
        if raw.get("error_code") in {
            "MODEL_OUTPUT_TRUNCATED", "MODEL_OUTPUT_FILTERED", "MODEL_SCHEMA_INVALID",
            "PROVIDER_TRANSIENT_ERROR", "PROVIDER_REQUEST_REJECTED", "PROVIDER_CLIENT_ERROR",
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
                safe["schema_diagnostics"].append(record)
        return safe

    def _guard(self, name: str, node: Callable) -> Callable:
        def guarded(state: AgentState):
            try:
                update = node(state)
                self._event(state, "node.completed", {"node": name})
                return update
            except GraphInterrupt:
                raise
            except Exception as exc:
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
        output, raw_usage = self.model.complete(stage, payload)
        usage = {"stage": stage, "outcome": "completed", **self._safe_usage(raw_usage)}
        self._event(state, "model.usage", usage)
        return output, [*state.get("usage", []), usage]

    def _plan(self, state: AgentState) -> dict:
        output, usage = self._complete(state, "plan", {
            "question": state["question"], "mode": state["mode"],
        })
        return {"plan": Plan.model_validate(output).model_dump(), "usage": usage}

    def _retrieve(self, state: AgentState) -> dict:
        chunks = self.store.get_chunks(state["workspace_id"], state["meeting_id"])
        if self.retriever is None:
            evidence, diagnostics = retrieve_for_question(
                chunks, state["question"], state["plan"]["queries"], max_chars=self.max_context_chars,
            )
        else:
            evidence, diagnostics = self.retriever.retrieve(
                state["workspace_id"], state["meeting_id"], chunks, state["question"],
                state["plan"]["queries"], max_chars=self.max_context_chars,
            )
        self._event(state, "retrieval.selected", diagnostics)
        multi_part_explanation = (state["mode"] == "qa"
            and len(state["plan"].get("aspects", [])) > 1
            and re.search(r"\b(?:why|explain|reason)\b|为什么|原因|理由|解释",
                          state["question"], flags=re.IGNORECASE) is not None)
        return {"evidence": [chunk.model_dump() for chunk in evidence],
                "retrieval_diagnostics": diagnostics,
                "review_required": (getattr(self.model, "review_all_replies", False)
                                    or sum(len(chunk.text) for chunk in chunks) > self.max_context_chars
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
                                response_kind=response_kind)
        history = self._audit_history(state, validation_errors=errors)
        self._event(state, "validation.checked", {
            "attempt": state.get("repair_count", 0) + 1, "errors": errors,
        })
        if errors:
            if state.get("repair_count", 0) < 1:
                return {"validation_errors": errors, "repair_count": 1, "next_step": "repair",
                        "draft_history": history}
            return {"validation_errors": errors, "status": "needs_review", "next_step": "end",
                    "draft_history": history}
        if (state.get("review_required") and state.get("evidence")
                and state.get("reviewed_attempt", -1) != state.get("repair_count", 0)):
            return {"validation_errors": [], "next_step": "review", "draft_history": history}
        if state["draft"]["insufficient_evidence"]:
            status, next_step = "insufficient_evidence", "end"
        elif state["mode"] == "actions" and state["draft"]["actions"]:
            status, next_step = "running", "proposal"
        else:
            status, next_step = "completed", "end"
        return {"validation_errors": [], "status": status, "next_step": next_step,
                "draft_history": history}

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
        output, usage = self._complete(state, "review", payload)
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
        # The model reviewer is a fallible quality check, not an authorization source.
        # Missing source evidence cannot be repaired by inventing another answer.
        if review["assessment"] == "insufficient" or state.get("repair_count", 0) >= 1:
            return update | {"validation_errors": errors, "status": "needs_review", "next_step": "end"}
        return update | {"validation_errors": errors, "repair_count": 1, "next_step": "repair"}

    def _proposal(self, state: AgentState) -> dict:
        proposal = self.store.save_proposal(
            state["workspace_id"], state["run_id"], state["draft"]["actions"],
        )
        return {"proposal_hash": proposal["proposal_hash"], "status": "awaiting_approval"}

    def _approval(self, state: AgentState) -> dict:
        proposal = self.store.get_proposal(state["workspace_id"], state["run_id"])
        if not proposal or proposal["proposal_hash"] != state["proposal_hash"]:
            raise Conflict("proposal checkpoint mismatch")
        if proposal["status"] == "pending":
            interrupt({
                "run_id": state["run_id"], "proposal_hash": state["proposal_hash"],
                "actions": proposal["actions"], "limitations": GROUNDING_LIMITATIONS,
            })
            # A resume value alone cannot grant authority; only the business DB can.
            proposal = self.store.get_proposal(state["workspace_id"], state["run_id"])
        if proposal["status"] in {"approved", "executed"}:
            return {"decision": "approve", "status": "running"}
        if proposal["status"] == "rejected":
            return {"decision": "reject", "status": "rejected"}
        raise Conflict("a durable approval decision is required")

    def _execute(self, state: AgentState) -> dict:
        tasks = self.store.execute_proposal(
            state["workspace_id"], state["run_id"], state["proposal_hash"],
        )
        return {"tasks": tasks, "status": "completed"}

    def _public_result(self, state: dict, workspace_id: str, run_id: str) -> dict:
        keys = [
            "plan", "evidence", "draft", "validation_errors", "repair_count",
            "proposal_hash", "decision", "tasks",
            "retrieval_diagnostics", "coverage_review", "draft_history", "review_required",
            "response", "citation_selection", "evidence_units",
        ]
        result = {key: state[key] for key in keys if key in state}
        # Events survive a crash between model completion and graph checkpointing.
        result["usage"] = [
            event["data"] for event in self.store.list_events(workspace_id, run_id)
            if event["event"] == "model.usage"
        ]
        result["limitations"] = list(GROUNDING_LIMITATIONS)
        return result

    def _sync(self, workspace_id: str, run_id: str) -> dict:
        run = self.store.get_run(workspace_id, run_id)
        snapshot = self.graph.get_state(self._config(workspace_id, run_id))
        if not snapshot.values:
            return run
        state = snapshot.values
        result = self._public_result(state, workspace_id, run_id)
        interrupted = any(task.interrupts for task in snapshot.tasks)
        if not snapshot.next:
            status = state.get("status", "completed")
            error = None
        elif interrupted:
            status, error = "awaiting_approval", None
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
            self.graph.invoke(graph_input, config=self._config(workspace_id, run_id))
        except Exception:
            snapshot = self.graph.get_state(self._config(workspace_id, run_id))
            error = {"code": "WORKFLOW_EXECUTION_FAILED", "retryable": True}
            self.store.update_run(
                workspace_id, run_id, status="failed", error=error,
                result=self._public_result(snapshot.values, workspace_id, run_id),
            )
            self.store.append_event(workspace_id, run_id, "run.failed", error)
            return self.store.get_run(workspace_id, run_id)
        return self._sync(workspace_id, run_id)

    def start(self, workspace_id: str, request: RunRequest) -> dict:
        with self._locked():
            run, created = self.store.create_run(workspace_id, request)
            if not created:
                return self._sync(workspace_id, run["run_id"])
            self.store.append_event(workspace_id, run["run_id"], "run.created", {"mode": request.mode})
            return self._drive(run, self._initial(run))

    def get(self, workspace_id: str, run_id: str) -> dict:
        with self._locked():
            return self._sync(workspace_id, run_id)

    def resume(self, workspace_id: str, run_id: str, approval: ApprovalRequest) -> dict:
        with self._locked():
            run = self._sync(workspace_id, run_id)
            proposal = self.store.get_proposal(workspace_id, run_id)
            if not proposal:
                raise Conflict("run has no reviewable proposal")
            # Commit the decision before executing any graph node. Repeating this
            # exact approval is safe after interruption or process loss.
            self.store.decide_proposal(
                workspace_id, run_id, approval.proposal_hash, approval.decision,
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

    def retry(self, workspace_id: str, run_id: str) -> dict:
        with self._locked():
            run = self._sync(workspace_id, run_id)
            if run["status"] in {"completed", "rejected", "needs_review", "insufficient_evidence"}:
                return run
            snapshot = self.graph.get_state(self._config(workspace_id, run_id))
            if not snapshot.values:
                graph_input = self._initial(run)
            elif any(task.interrupts for task in snapshot.tasks):
                proposal = self.store.get_proposal(workspace_id, run_id)
                if not proposal or proposal["status"] == "pending":
                    return run
                decision = "reject" if proposal["status"] == "rejected" else "approve"
                graph_input = Command(resume={
                    "decision": decision, "proposal_hash": proposal["proposal_hash"],
                })
            else:
                graph_input = None
            self.store.append_event(workspace_id, run_id, "run.retry", {})
            return self._drive(run, graph_input)

    def close(self):
        with self._thread_lock:
            if self._closed:
                return
            with self._locked():
                self._connection.close()
                self._closed = True
