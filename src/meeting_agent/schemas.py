"""Shared contracts. The model proposes content; it never chooses its authority."""

from datetime import date
from typing import Annotated, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_serializer,
    model_validator,
)

ExactText = Annotated[str, StringConstraints(strip_whitespace=False)]
QuestionAspect = Annotated[str, StringConstraints(min_length=1, max_length=160)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TranscriptSegment(StrictModel):
    """An annotation on original transcript characters (zero-based, half-open).

    Timestamps are seconds from the beginning of the recording. An annotation
    can describe a turn or a chapter; omitted metadata is never inferred here.
    """

    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)
    speaker: str | None = Field(default=None, min_length=1)
    timestamp_start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    timestamp_end: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    topic: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def valid_range(self):
        if self.char_end <= self.char_start:
            raise ValueError("segment char_end must be greater than char_start")
        if (self.timestamp_start is not None and self.timestamp_end is not None
                and self.timestamp_end < self.timestamp_start):
            raise ValueError("segment timestamp_end must not precede timestamp_start")
        return self


class MeetingInput(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    meeting_date: date | None = None
    meeting_timezone: str | None = Field(default=None, max_length=100)
    transcript: ExactText = Field(min_length=1, max_length=200_000)
    segments: list[TranscriptSegment] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def preserve_legacy_optional_timezone(self, handler):
        values = handler(self)
        if values.get("meeting_timezone") is None:
            values.pop("meeting_timezone", None)
        return values

    @field_validator("meeting_timezone")
    @classmethod
    def valid_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("meeting_timezone must be an IANA timezone") from None
        return value

    @field_validator("transcript")
    @classmethod
    def nonblank_transcript(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("transcript must contain text")
        return value

    @model_validator(mode="after")
    def valid_segments(self):
        previous_end = 0
        for segment in self.segments:
            if segment.char_start < previous_end:
                raise ValueError("segments must be ordered and non-overlapping")
            if segment.char_end > len(self.transcript):
                raise ValueError("segment exceeds transcript character range")
            previous_end = segment.char_end
        return self


class SourceContextSpan(StrictModel):
    """An exact source interval used only to contextualize a search embedding."""

    char_start: int = Field(ge=0, strict=True)
    char_end: int = Field(gt=0, strict=True)
    role: Literal["antecedent", "question", "previous_clause"]

    @model_validator(mode="after")
    def valid_range(self):
        if self.char_end <= self.char_start:
            raise ValueError("context char_end must be greater than char_start")
        return self


class Chunk(StrictModel):
    chunk_id: str
    meeting_id: str
    workspace_id: str | None = None
    source_revision: str | None = None
    ordinal: int
    text: ExactText
    line_start: int
    line_end: int
    char_start: int
    char_end: int
    parent_id: str | None = None
    speaker: str | None = None
    speakers: list[str] = Field(default_factory=list)
    timestamp_start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    timestamp_end: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    topic: str | None = None
    segments: list[TranscriptSegment] = Field(default_factory=list)
    chunking_version: str | None = None
    # Search context never replaces the exact cited source body or metadata.
    search_text: ExactText | None = None
    search_context_spans: list[SourceContextSpan] = Field(default_factory=list)
    search_context_reason: str | None = Field(default=None, min_length=1)

    @field_validator("search_text")
    @classmethod
    def nonblank_search_text(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("search_text must contain text when provided")
        return value


class Citation(StrictModel):
    chunk_id: str = Field(min_length=1, max_length=128)
    quote: ExactText = Field(min_length=4, max_length=800)
    evidence_id: str | None = None
    meeting_id: str | None = None
    workspace_id: str | None = None
    source_revision: str | None = None
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)

    @model_serializer(mode="wrap")
    def preserve_legacy_wire_shape(self, handler):
        # Optional provenance is additive only when present, preserving the
        # original {chunk_id, quote} contract for legacy providers and hashes.
        return {key: value for key, value in handler(self).items() if value is not None}

    @field_validator("quote")
    @classmethod
    def meaningful_quote(cls, value: str) -> str:
        if len(value.strip()) < 4:
            raise ValueError("quote must contain at least four non-padding characters")
        return value


class FieldSupport(StrictModel):
    """A provenance assertion, independently checked against server authority."""

    origin: Literal["meeting_explicit", "meeting_inferred", "human_override", "human_added"] = "meeting_explicit"
    support: Literal["supported", "contradicted", "insufficient", "ambiguous"] = "supported"
    raw_value: str | None = Field(default=None, max_length=1000)
    supporting_evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    contradicting_evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    derivation: str | None = Field(default=None, max_length=1000)
    human_change_event_id: str | None = Field(default=None, max_length=128)


class Claim(StrictModel):
    text: str = Field(min_length=1, max_length=1000)
    citations: list[Citation] = Field(min_length=1, max_length=5)
    field_support: dict[Literal["text"], FieldSupport] = Field(default_factory=dict)


class ActionFacts(StrictModel):
    item_id: str | None = Field(default=None, min_length=1, max_length=128)
    source_action_quote: ExactText | None = Field(default=None, min_length=1, max_length=1000)
    title: str = Field(min_length=1, max_length=200)
    owner: str | None = Field(default=None, max_length=100,
                              description="Unknown owner stays null; missing ownership does not turn a confirmed commitment into a conditional task.")
    due_date: str | None = Field(default=None, max_length=100,
                                 description="Exact date phrase from evidence; never infer a date.")
    due_raw: str | None = Field(default=None, max_length=100)
    due_date_derivation: str | None = Field(default=None, max_length=1000)
    due_date_ambiguous: bool = False
    owner_raw: str | None = Field(default=None, max_length=100)
    semantic_status: Literal["proposed", "confirmed", "conditional", "superseded", "cancelled", "conflicted"] = Field(default="confirmed",
        description="Status of the meeting commitment, independent of missing owner/date fields. conditional requires a genuine source-supported business prerequisite.")
    condition: str | None = Field(default=None, max_length=1000,
        description="A source-supported execution prerequisite; not a missing owner/date, explanation, scope exclusion, or an explicit lack of dependency.")
    condition_status: Literal["unknown", "unmet", "fulfilled", "waived_by_human"] = Field(default="unknown",
        description="unknown means fulfillment was not established; it never authorizes execution of a conditional task.")
    duplicate_resolution: Literal["unresolved", "confirmed_distinct"] = "unresolved"
    supersedes_item_ids: list[str] = Field(default_factory=list, max_length=30)
    related_item_ids: list[str] = Field(default_factory=list, max_length=30)
    relation_type: Literal["supersedes", "cancels", "confirms", "coreference"] | None = None
    field_support: dict[Literal["title", "owner", "due_date", "condition", "condition_status", "semantic_status", "duplicate_resolution"], FieldSupport] = Field(default_factory=dict)

    @field_validator("owner", "due_date")
    @classmethod
    def empty_is_none(cls, value: str | None) -> str | None:
        return value or None


class Action(ActionFacts):
    citations: list[Citation] = Field(min_length=1, max_length=5)


class Draft(StrictModel):
    answer: list[Claim] = Field(default_factory=list, max_length=12)
    actions: list[Action] = Field(default_factory=list, max_length=256)
    uncertainties: list[str] = Field(default_factory=list, max_length=12)
    insufficient_evidence: bool = False


class ResponseInfo(StrictModel):
    """Reply intent is distinct from the run's execution lifecycle."""

    kind: Literal["answer", "actions", "abstain", "clarify"]
    clarification_question: str | None = Field(default=None, min_length=4, max_length=500)
    clarification_options: list[str] = Field(default_factory=list, max_length=5)
    missing_information: list[str] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def consistent_reply(self):
        if self.kind == "clarify":
            if not self.clarification_question or not self.clarification_question.strip():
                raise ValueError("clarification requires a visible question")
        elif self.clarification_question is not None or self.clarification_options:
            raise ValueError("only clarification may contain a clarification question/options")
        for values in (self.clarification_options, self.missing_information):
            if any(not value.strip() or len(value) > 500 for value in values):
                raise ValueError("response details must contain 1-500 characters")
        return self


EvidenceId = Annotated[str, StringConstraints(min_length=1, max_length=128, strip_whitespace=False)]


class ModelClaim(StrictModel):
    text: str = Field(min_length=1, max_length=1000)
    evidence_ids: list[EvidenceId] = Field(min_length=1, max_length=5)
    field_support: dict[Literal["text"], FieldSupport] = Field(default_factory=dict)


class ModelAction(ActionFacts):
    # Human identity confirmation is never an authority a model can grant.
    duplicate_resolution: Literal["unresolved"] = "unresolved"
    evidence_ids: list[EvidenceId] = Field(min_length=1, max_length=5)


class ModelDraft(StrictModel):
    """Provider wire contract: select source IDs; never generate a quote string."""

    response: ResponseInfo
    answer: list[ModelClaim] = Field(default_factory=list, max_length=12)
    actions: list[ModelAction] = Field(default_factory=list, max_length=256)
    uncertainties: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def shape_matches_intent(self):
        kind = self.response.kind
        if kind in {"abstain", "clarify"} and (self.answer or self.actions):
            raise ValueError("abstention/clarification cannot contain assertions or action proposals")
        if kind == "answer" and (not self.answer or self.actions):
            raise ValueError("answer requires claims and cannot contain actions")
        if kind == "actions" and not self.actions:
            raise ValueError("actions response requires an action proposal")
        if kind == "abstain" and not (self.response.missing_information or self.uncertainties):
            raise ValueError("abstention must explain the missing information")
        return self


class ModelActionExtraction(StrictModel):
    """A successful empty list is distinct from an empty provider response."""

    actions: list[ModelAction] = Field(max_length=256)
    uncertainties: list[str] = Field(default_factory=list, max_length=12)


class CandidateDisposition(StrictModel):
    """A source-anchored accounting entry, not permission to discard a task."""

    candidate_id: EvidenceId
    disposition: Literal["retained", "merged", "superseded", "cancelled", "not_action"]
    target_item_id: EvidenceId | None
    evidence_ids: list[EvidenceId] = Field(min_length=1, max_length=10)
    reason: str = Field(min_length=1, max_length=600)


class ModelActionReconciliation(ModelActionExtraction):
    dispositions: list[CandidateDisposition] = Field(max_length=256)


class Plan(StrictModel):
    queries: list[str] = Field(min_length=1, max_length=3)
    aspects: list[QuestionAspect] = Field(default_factory=list, max_length=6,
                                         description="Coverage requirements derived only from the question, never guessed answers.")
    rationale: str = Field(max_length=500, description="Brief retrieval strategy, not hidden reasoning.")

    @field_validator("queries")
    @classmethod
    def valid_queries(cls, value: list[str]) -> list[str]:
        if any(not q.strip() or len(q) > 300 for q in value):
            raise ValueError("queries must contain 1-300 characters")
        return [q.strip() for q in value]


class CoverageReview(StrictModel):
    assessment: Literal["complete", "incomplete", "insufficient"]
    missing_aspects: list[QuestionAspect] = Field(default_factory=list, max_length=6)
    rationale: str = Field(max_length=600, description="Brief evidence-grounded coverage assessment, not hidden reasoning.")


class ReviewIssue(StrictModel):
    code: Literal["missing_required", "correction_not_applied", "contradiction", "unsupported_claim",
                  "citation_support", "unresolved_reference", "task_scope", "negation",
                  "condition", "date_derivation", "cancelled_action", "field_provenance"]
    detail: str = Field(min_length=1, max_length=320)
    claim_index: int | None = Field(default=None, ge=0, le=11, description="Zero-based answer index, if applicable")
    action_index: int | None = Field(default=None, ge=0, le=255, description="Zero-based action index, if applicable")
    item_id: str | None = Field(default=None, max_length=128)
    field_path: str | None = Field(default=None, max_length=200)
    error_type: Literal["content_error", "evidence_gap", "contradiction", "source_or_scope_error"] | None = None
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    suggested_action: Literal["repair", "supplement", "clarify", "stop"] | None = None

    @model_serializer(mode="wrap")
    def preserve_legacy_optional_details(self, handler):
        values = handler(self)
        for field in ("item_id", "field_path", "error_type", "evidence_ids", "suggested_action"):
            if values.get(field) is None or values.get(field) == []:
                values.pop(field, None)
        return values


class ModelCoverageReview(CoverageReview):
    issues: list[ReviewIssue] = Field(default_factory=list, max_length=8)


class ActionReviewIssue(ReviewIssue):
    """Action review has a bounded field vocabulary separate from legacy QA."""

    field_path: Literal[
        "actions", "title", "owner", "owner_raw", "due_date", "due_raw",
        "due_date_derivation", "condition", "condition_status", "semantic_status",
        "citations", "source_action_quote", "duplicate_resolution", "related_item_ids",
        "supersedes_item_ids", "relation_type", "field_support.title.derivation",
        "field_support.owner.derivation", "field_support.due_date.derivation",
        "field_support.condition.derivation", "field_support.condition_status.derivation",
        "field_support.semantic_status.derivation", "field_support.duplicate_resolution.derivation",
    ]
    error_type: Literal["content_error", "evidence_gap", "contradiction", "source_or_scope_error"]
    suggested_action: Literal["repair", "supplement", "clarify", "stop"]


class ModelActionCoverageReview(CoverageReview):
    issues: list[ActionReviewIssue] = Field(default_factory=list, max_length=8)


class AnchoredReviewIssue(ReviewIssue):
    assertion_quote: str | None = Field(default=None, min_length=1, max_length=320,
                                       description="Exact short substring of the criticized draft/response, not source evidence")
    requirement_quote: str | None = Field(default=None, min_length=1, max_length=320,
                                         description="Exact short substring of the user's question establishing the requirement")


class AnchoredCoverageReview(CoverageReview):
    issues: list[AnchoredReviewIssue] = Field(default_factory=list, max_length=8)


class RetrievalFilters(StrictModel):
    """Exact metadata constraints; times use an inclusive recording interval."""

    speaker: str | None = Field(default=None, min_length=1)
    topic: str | None = Field(default=None, min_length=1)
    timestamp_start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    timestamp_end: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_time_range(self):
        if (self.timestamp_start is not None and self.timestamp_end is not None
                and self.timestamp_end < self.timestamp_start):
            raise ValueError("filter timestamp_end must not precede timestamp_start")
        return self


class RunRequest(StrictModel):
    meeting_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal["qa", "actions"] = "qa"
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)
    retrieval_filters: RetrievalFilters | None = None
    scope: Literal["auto", "targeted", "full"] = "auto"
    task_type: Literal["targeted_qa", "aspect_qa", "targeted_actions", "full_actions"] | None = None

    @model_validator(mode="after")
    def consistent_scope(self):
        if self.task_type and self.task_type.endswith("actions") != (self.mode == "actions"):
            raise ValueError("task_type must match mode")
        if self.scope == "full" and self.mode != "actions":
            raise ValueError("full scope is only supported for actions")
        if self.scope == "targeted" and self.task_type == "full_actions":
            raise ValueError("full_actions conflicts with targeted scope")
        if self.scope == "full" and self.task_type == "targeted_actions":
            raise ValueError("targeted_actions conflicts with full scope")
        return self


class ApprovalRequest(StrictModel):
    proposal_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approve", "reject"]
    revision: int | None = Field(default=None, ge=1)


class ProposalEditRequest(StrictModel):
    base_revision: int = Field(ge=1)
    base_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    patches: dict[str, dict] = Field(default_factory=dict, max_length=256)
    selected_item_ids: list[str] | None = Field(default=None, max_length=256)
    reason: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)

    @field_validator("patches")
    @classmethod
    def editable_fields_only(cls, value):
        allowed = {"title", "owner", "due_date", "condition_status", "duplicate_resolution"}
        for item_id, patch in value.items():
            if not item_id or not patch or set(patch) - allowed:
                raise ValueError("proposal patch contains an unknown item or non-editable field")
            for field, updated in patch.items():
                if field == "title":
                    if not isinstance(updated, str) or not updated.strip() or len(updated) > 200:
                        raise ValueError("edited title must contain 1-200 characters")
                elif field == "duplicate_resolution":
                    if updated != "confirmed_distinct":
                        raise ValueError("duplicate resolution requires an explicit distinct-task confirmation")
                elif field == "condition_status":
                    if not isinstance(updated, str) or updated not in {"unknown", "unmet", "fulfilled", "waived_by_human"}:
                        raise ValueError("unsupported condition status")
                elif updated is not None and (not isinstance(updated, str) or len(updated) > 100):
                    raise ValueError("edited field must be short text or null")
        return value

    @model_validator(mode="after")
    def has_change(self):
        if not self.patches and self.selected_item_ids is None:
            raise ValueError("an edit requires field changes or an explicit selection")
        if self.selected_item_ids is not None and len(self.selected_item_ids) != len(set(self.selected_item_ids)):
            raise ValueError("selected item IDs must be unique")
        return self


class ProposalCancelRequest(StrictModel):
    base_revision: int = Field(ge=1)
    base_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=2000)
