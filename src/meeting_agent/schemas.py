"""Shared contracts. The model proposes content; it never chooses its authority."""

from datetime import date
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

ExactText = Annotated[str, StringConstraints(strip_whitespace=False)]
QuestionAspect = Annotated[str, StringConstraints(min_length=1, max_length=160)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MeetingInput(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    meeting_date: date | None = None
    transcript: ExactText = Field(min_length=1, max_length=200_000)

    @field_validator("transcript")
    @classmethod
    def nonblank_transcript(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("transcript must contain text")
        return value


class Chunk(StrictModel):
    chunk_id: str
    meeting_id: str
    ordinal: int
    text: ExactText
    line_start: int
    line_end: int
    char_start: int
    char_end: int


class Citation(StrictModel):
    chunk_id: str = Field(min_length=1, max_length=128)
    quote: ExactText = Field(min_length=4, max_length=800)

    @field_validator("quote")
    @classmethod
    def meaningful_quote(cls, value: str) -> str:
        if len(value.strip()) < 4:
            raise ValueError("quote must contain at least four non-padding characters")
        return value


class Claim(StrictModel):
    text: str = Field(min_length=1, max_length=1000)
    citations: list[Citation] = Field(min_length=1, max_length=5)


class Action(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    owner: str | None = Field(default=None, max_length=100)
    due_date: str | None = Field(default=None, max_length=100,
                                 description="Exact date phrase from evidence; never infer a date.")
    citations: list[Citation] = Field(min_length=1, max_length=5)

    @field_validator("owner", "due_date")
    @classmethod
    def empty_is_none(cls, value: str | None) -> str | None:
        return value or None


class Draft(StrictModel):
    answer: list[Claim] = Field(default_factory=list, max_length=12)
    actions: list[Action] = Field(default_factory=list, max_length=12)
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


class ModelAction(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    owner: str | None = Field(default=None, max_length=100)
    due_date: str | None = Field(default=None, max_length=100)
    evidence_ids: list[EvidenceId] = Field(min_length=1, max_length=5)


class ModelDraft(StrictModel):
    """Provider wire contract: select source IDs; never generate a quote string."""

    response: ResponseInfo
    answer: list[ModelClaim] = Field(default_factory=list, max_length=12)
    actions: list[ModelAction] = Field(default_factory=list, max_length=12)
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
                  "citation_support", "unresolved_reference", "task_scope"]
    detail: str = Field(min_length=1, max_length=320)
    claim_index: int | None = Field(default=None, ge=0, le=11, description="Zero-based answer index, if applicable")
    action_index: int | None = Field(default=None, ge=0, le=11, description="Zero-based action index, if applicable")


class ModelCoverageReview(CoverageReview):
    issues: list[ReviewIssue] = Field(default_factory=list, max_length=8)


class AnchoredReviewIssue(ReviewIssue):
    assertion_quote: str | None = Field(default=None, min_length=1, max_length=320,
                                       description="Exact short substring of the criticized draft/response, not source evidence")
    requirement_quote: str | None = Field(default=None, min_length=1, max_length=320,
                                         description="Exact short substring of the user's question establishing the requirement")


class AnchoredCoverageReview(CoverageReview):
    issues: list[AnchoredReviewIssue] = Field(default_factory=list, max_length=8)


class RunRequest(StrictModel):
    meeting_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal["qa", "actions"] = "qa"
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)


class ApprovalRequest(StrictModel):
    proposal_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approve", "reject"]
