"""Shared contracts. The model proposes content; it never chooses its authority."""

from datetime import date
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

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


class RunRequest(StrictModel):
    meeting_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal["qa", "actions"] = "qa"
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)


class ApprovalRequest(StrictModel):
    proposal_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approve", "reject"]
