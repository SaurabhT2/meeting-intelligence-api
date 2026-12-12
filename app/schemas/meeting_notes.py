from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import APIModel


class EvidencePoint(APIModel):
    text: str = Field(min_length=1)
    start_seconds: float | None = Field(default=None, ge=0)


class MeetingDecision(EvidencePoint):
    rationale: str | None = None


class MeetingActionItem(EvidencePoint):
    owner: str | None = None
    due_date: date | None = None
    status: str = "open"


class MeetingNotesSectionItem(APIModel):
    text: str = Field(min_length=1)
    start_seconds: float | None = Field(default=None, ge=0)
    owner: str | None = None
    due_date: date | None = None
    rationale: str | None = None
    status: str | None = None


class MeetingNotesSection(APIModel):
    key: str = Field(min_length=1, max_length=80)
    heading: str = Field(min_length=1, max_length=160)
    items: list[MeetingNotesSectionItem] = Field(default_factory=list)


class MeetingNotes(APIModel):
    title: str
    executive_summary: str
    key_points: list[EvidencePoint] = Field(default_factory=list)
    decisions: list[MeetingDecision] = Field(default_factory=list)
    action_items: list[MeetingActionItem] = Field(default_factory=list)
    open_questions: list[EvidencePoint] = Field(default_factory=list)
    themes: list[EvidencePoint] = Field(default_factory=list)
    risks: list[EvidencePoint] = Field(default_factory=list)
    opportunities: list[EvidencePoint] = Field(default_factory=list)
    stakeholder_positions: list[EvidencePoint] = Field(default_factory=list)
    sentiment_observations: list[EvidencePoint] = Field(default_factory=list)
    recommendations: list[EvidencePoint] = Field(default_factory=list)
    suggested_actions: list[EvidencePoint] = Field(default_factory=list)
    participants: list[str] = Field(default_factory=list)
    sections: list[MeetingNotesSection] = Field(default_factory=list)
    generation_tone: Literal["professional", "concise", "warm", "executive"] = "professional"
    generation_language: Literal["auto", "en", "hi", "zh", "ja", "ko"] = "auto"


class MeetingNotesRequest(APIModel):
    model: str | None = Field(default=None, min_length=1, max_length=120)
    template_id: UUID | None = None
    regenerate: bool = False
    tone: Literal["professional", "concise", "warm", "executive"] = "professional"
    output_language: Literal["auto", "en", "hi", "zh", "ja", "ko"] = "auto"


class MeetingNotesJobResponse(APIModel):
    meeting_id: str
    job_id: str | None = None
    status: str
    artifact_id: str | None = None
    generated_by: str | None = None
    error_code: str | None = None
    template_id: str | None = None
    tone: Literal["professional", "concise", "warm", "executive"] = "professional"
    output_language: Literal["auto", "en", "hi", "zh", "ja", "ko"] = "auto"


class MeetingNotesResponse(APIModel):
    meeting_id: str
    artifact_id: str
    generated_by: str
    notes: MeetingNotes
    template_id: str | None = None
    template_name: str | None = None


class NotesTemplateSection(APIModel):
    key: str = Field(min_length=1, max_length=80)
    heading: str = Field(min_length=1, max_length=160)


class MeetingNotesTemplate(APIModel):
    id: str
    owner_id: str | None = None
    name: str
    description: str
    prompt: str
    sections: list[NotesTemplateSection] = Field(default_factory=list)
    is_builtin: bool
    created_at: str


class MeetingNotesTemplateCreate(APIModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    prompt: str = Field(min_length=1, max_length=12000)
    sections: list[NotesTemplateSection] = Field(min_length=1, max_length=20)


class MeetingNotesTemplateUpdate(APIModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    prompt: str = Field(min_length=1, max_length=12000)
    sections: list[NotesTemplateSection] = Field(min_length=1, max_length=20)


class Speaker(APIModel):
    speaker_id: str
    label: str
    speaking_seconds: float = Field(ge=0)


class TranscriptWord(APIModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    word: str
    probability: float | None = Field(default=None, ge=0, le=1)


class TranscriptSegment(APIModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str
    speaker_id: str | None = None
    words: list[TranscriptWord] = Field(default_factory=list)


class DiarizationResult(APIModel):
    speakers: list[Speaker] = Field(default_factory=list)
    segments: list[TranscriptSegment] = Field(default_factory=list)
    provider: str
    model: str
