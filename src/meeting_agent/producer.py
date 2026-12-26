"""Deterministic workbench planning and typed, versioned delivery contracts.

The producer chooses existing workflow entry points. It never generates meeting
content, grants approval, or invokes a model. Summary and actions both depend on
the source and configuration, rather than on one another's generated text.
"""

from typing import Literal

from pydantic import Field, field_validator, model_validator

from meeting_agent.schemas import StrictModel
from meeting_agent.storage import _hash

PRODUCER_VERSION = "meeting-producer-v1"
SUMMARY_REQUIREMENT = "请依据原文概括会议的主要议题、已确认的决定及尚未解决的问题，区分建议和最终决定。"
ACTIONS_REQUIREMENT = "整理全部已确认或有条件的行动项，保留缺失的负责人和日期，不要凭空补全。"
PHASE_LABELS = {"summary": "会议纪要", "actions": "行动清单", "question": "问答"}


class RequirementsPatch(StrictModel):
    summary: str | None = Field(default=None, min_length=1, max_length=2000)
    actions: str | None = Field(default=None, min_length=1, max_length=2000)
    question: str | None = Field(default=None, min_length=1, max_length=2000)

    @field_validator("summary", "actions", "question")
    @classmethod
    def nonblank(cls, value):
        if value is None or not value.strip():
            raise ValueError("a supplied requirement must be nonblank text")
        return value.strip()

    @model_validator(mode="after")
    def has_requirement(self):
        if not self.model_fields_set:
            raise ValueError("at least one requirement must be supplied")
        return self


class TaskBrief(StrictModel):
    phase: Literal["summary", "actions", "question"]
    label: str
    objective: str = Field(min_length=1, max_length=2000)
    mode: Literal["qa", "actions"]
    scope: Literal["targeted", "full"]
    required_artifact: Literal["grounded_answer", "reviewed_action_set"]
    acceptance_criteria: list[str] = Field(min_length=1)
    dependencies: list[str] = Field(min_length=1)
    input_fingerprint: str


class ProducerPlan(StrictModel):
    version: Literal["meeting-producer-v1"] = PRODUCER_VERSION
    meeting_id: str
    source_fingerprint: str
    config_fingerprint: str
    tasks: list[TaskBrief] = Field(min_length=1, max_length=2)


class StageArtifact(StrictModel):
    phase: Literal["summary", "actions", "question"]
    label: str
    artifact_id: str
    run_id: str | None = None
    source_fingerprint: str
    config_fingerprint: str
    input_fingerprint: str
    dependency_fingerprints: dict[str, str]
    reused_from_job_id: str | None = None
    parent_run_id: str | None = None
    result_fingerprint: str | None = None
    state: str = "planned"


class MeetingProducer:
    """A code-owned producer; no model client or mutable memory is available."""

    @staticmethod
    def requirements(kind: str, question: str = "") -> dict[str, str]:
        if kind == "analysis":
            return {"summary": SUMMARY_REQUIREMENT, "actions": ACTIONS_REQUIREMENT}
        if kind == "question" and isinstance(question, str) and 0 < len(question.strip()) <= 2000:
            return {"question": question.strip()}
        raise ValueError("unsupported job kind or blank question")

    @staticmethod
    def update_requirements(kind: str, current: dict, patch: dict) -> dict[str, str]:
        values = RequirementsPatch.model_validate(patch).model_dump(exclude_unset=True)
        allowed = {"summary", "actions"} if kind == "analysis" else {"question"}
        if set(values) - allowed:
            raise ValueError("requirement does not belong to this job kind")
        return {**current, **values}

    @staticmethod
    def source_fingerprint(meeting: dict) -> str:
        return _hash({key: meeting.get(key) for key in (
            "workspace_id", "meeting_id", "source_revision", "title", "transcript",
            "meeting_date", "meeting_timezone", "segments",
        )})

    @staticmethod
    def configuration(workflow) -> dict:
        # These are already public, explicitly whitelisted Workflow snapshots.
        # Never serialize Settings, clients, __dict__, tokens, or environment.
        from meeting_agent.prompts import PROMPT_VERSION
        from meeting_agent.provider import REFACTOR_CONTRACT_VERSION

        model = getattr(workflow, "model", None)
        model_config = model._configuration() if hasattr(model, "_configuration") else {}
        retrieval = workflow._retrieval_snapshot() if hasattr(workflow, "_retrieval_snapshot") else {}
        configuration = {"producer_version": PRODUCER_VERSION, "prompt_version": PROMPT_VERSION,
                "refactor_contract_version": REFACTOR_CONTRACT_VERSION,
                "model_class": type(model).__name__, "model_configuration": model_config,
                "retrieval": retrieval, "refactor_options": getattr(workflow, "refactor_options", {}),
                "max_context_chars": getattr(workflow, "max_context_chars", None),
                "refactor_enabled": getattr(workflow, "refactor_enabled", False)}
        if configuration["refactor_options"].get("specialist_review_enabled"):
            from meeting_agent.specialist_review import SPECIALIST_REVIEW_VERSION

            configuration["specialist_review_version"] = SPECIALIST_REVIEW_VERSION
        return configuration

    def plan(self, kind: str, meeting: dict, configuration: dict, requirements: dict) -> ProducerPlan:
        # Validate complete requirements as well as patches, including legacy jobs.
        expected = {"summary", "actions"} if kind == "analysis" else {"question"} if kind == "question" else set()
        if not expected or set(requirements) != expected:
            raise ValueError("job requirements do not match its kind")
        requirements = self.update_requirements(kind, {}, requirements)
        tasks = []
        for phase in ("summary", "actions", "question"):
            if phase not in requirements:
                continue
            action = phase == "actions"
            contract = {"phase": phase, "objective": requirements[phase],
                        "mode": "actions" if action else "qa", "scope": "full" if action else "targeted",
                        "required_artifact": "reviewed_action_set" if action else "grounded_answer"}
            criteria = (["全文扫描、候选归并和语义复核均完成", "行动字段有来源；未知值保留缺口",
                         "非空结果交付独立待审批提案；完整空清单也是合法产物"] if action else
                        ["答复覆盖用户需求且引用有效", "无法回答或须澄清时明确交付缺口，不算已回答"])
            tasks.append(TaskBrief(**contract, label=PHASE_LABELS[phase], acceptance_criteria=criteria,
                                   dependencies=["source", "configuration", f"requirement:{phase}"],
                                   input_fingerprint=_hash({"version": PRODUCER_VERSION, **contract})))
        return ProducerPlan(meeting_id=meeting["meeting_id"],
                            source_fingerprint=self.source_fingerprint(meeting),
                            config_fingerprint=_hash(configuration), tasks=tasks)

    @staticmethod
    def artifact(job_id: str, task: TaskBrief, plan: ProducerPlan, *, previous: dict | None = None,
                 reused_from_job_id: str | None = None) -> StageArtifact:
        previous = previous or {}
        return StageArtifact(phase=task.phase, label=task.label, artifact_id=f"{job_id}:{task.phase}",
            source_fingerprint=plan.source_fingerprint, config_fingerprint=plan.config_fingerprint,
            input_fingerprint=task.input_fingerprint,
            dependency_fingerprints={"source": plan.source_fingerprint, "configuration": plan.config_fingerprint,
                                     f"requirement:{task.phase}": task.input_fingerprint},
            run_id=previous.get("run_id") if reused_from_job_id else None,
            parent_run_id=previous.get("run_id"), reused_from_job_id=reused_from_job_id,
            result_fingerprint=previous.get("result_fingerprint") if reused_from_job_id else None,
            state=previous.get("state", "planned") if reused_from_job_id else "planned")


READINESS_LABELS = {
    "ready_for_approval": "产物就绪，待审批", "needs_review": "需要人工复核", "incomplete": "产物不完整",
    "insufficient_evidence": "证据不足", "no_actions": "已完整检查，无行动项", "answered": "回答已就绪",
    "failed": "处理失败", "pending": "处理中", "approved": "已批准，待落库", "completed": "已完成",
    "rejected": "提案已拒绝", "cancelled": "已取消",
}
READY_READINESS = frozenset({"ready_for_approval", "no_actions", "answered", "approved", "completed"})


def phase_readiness(phase: str, run: dict | None, proposal: dict | None = None) -> str:
    """Classify an actual deliverable; a finished invocation is insufficient."""
    if not run:
        return "pending"
    status, result = run["status"], run.get("result") or {}
    if status in {"failed", "needs_migration", "budget_exhausted"}:
        return "failed"
    if status == "incomplete":
        return "incomplete"
    if status == "needs_review" and phase != "actions":
        return "needs_review"
    if status in {"rejected", "cancelled"}:
        return status
    if (result.get("response") or {}).get("kind") == "clarify":
        return "needs_review"
    draft = result.get("draft") or {}
    if (status == "insufficient_evidence" or draft.get("insufficient_evidence")
            or (result.get("response") or {}).get("kind") == "abstain"):
        return "insufficient_evidence"
    if phase != "actions":
        if status == "completed":
            return "answered" if draft.get("answer") else "incomplete"
        return "pending"
    coverage = result.get("coverage") or {}
    human_review = result.get("human_review_resolution") or {}
    reviewed = (coverage.get("reconciliation_complete") is True and coverage.get("review_complete") is True
                or bool(proposal) and human_review.get("source_reviewed") is True)
    if coverage.get("scan_complete") is not True or not reviewed:
        if status == "needs_review":
            return "needs_review"
        return "pending" if status in {"running", "queued"} else "incomplete"
    if proposal:
        return {"awaiting_approval": "ready_for_approval", "needs_review": "needs_review",
                "pending": "needs_review", "approved": "approved", "executed": "completed",
                "no_actions": "no_actions",
                "rejected": "rejected", "cancelled": "cancelled"}.get(proposal.get("status"), "incomplete")
    if status == "needs_review":
        return "needs_review"
    if (status == "completed" and draft.get("actions") == []
            and not result.get("validation_errors")):
        return "no_actions"
    return "pending" if status in {"queued", "running"} else "incomplete"


def delivery_readiness(phase_results: list[dict]) -> dict:
    """Aggregate independently from the background job lifecycle."""
    readinesses = {item["readiness"] for item in phase_results}
    priority = ("failed", "incomplete", "needs_review", "insufficient_evidence", "cancelled", "rejected",
                "pending", "ready_for_approval", "approved", "completed", "no_actions", "answered")
    readiness = next((value for value in priority if value in readinesses), "pending")
    return {"readiness": readiness, "readiness_label": READINESS_LABELS[readiness],
            "ready": bool(phase_results) and all(value in READY_READINESS for value in readinesses),
            "phase_results": phase_results,
            "blockers": [item["phase"] for item in phase_results if item["readiness"] not in READY_READINESS]}
