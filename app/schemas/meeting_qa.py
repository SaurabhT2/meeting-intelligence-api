from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import APIModel


class MeetingQuestionRequest(APIModel):
    question: str = Field(min_length=3, max_length=4000)
    model: str | None = Field(default=None, max_length=120)


class MeetingQuestionCitation(APIModel):
    evidence_id: str
    meeting_id: UUID
    title: str
    start_seconds: float | None = None
    end_seconds: float | None = None
    quote: str


class MeetingQuestionEvidenceItem(APIModel):
    text: str
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)


class MeetingQuestionResponse(APIModel):
    answer: str
    citations: list[MeetingQuestionCitation] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "low"
    abstained: bool = False
    unanswered_questions: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    unanswered_question_evidence: list[MeetingQuestionEvidenceItem] = Field(default_factory=list)
    contradiction_evidence: list[MeetingQuestionEvidenceItem] = Field(default_factory=list)
    model: str


class MeetingReportRequest(APIModel):
    meeting_ids: list[UUID] = Field(min_length=1, max_length=20)
    question: str = Field(
        default="Prepare a concise report of key themes, decisions, risks and actions.",
        min_length=3,
        max_length=4000,
    )
    model: str | None = Field(default=None, max_length=120)


class SaveMeetingAnswerRequest(APIModel):
    question: str = Field(min_length=3, max_length=4000)
    answer: str = Field(min_length=1, max_length=20000)
    citations: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    meeting_ids: list[UUID] = Field(default_factory=list, max_length=20)
    title: str | None = Field(default=None, max_length=300)
    confidence: Literal["high", "medium", "low"] = "low"
    prompt_version: str | None = Field(default=None, max_length=100)
