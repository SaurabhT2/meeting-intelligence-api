from datetime import date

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


class MeetingNotes(APIModel):
    title: str
    executive_summary: str
    key_points: list[EvidencePoint] = Field(default_factory=list)
    decisions: list[MeetingDecision] = Field(default_factory=list)
    action_items: list[MeetingActionItem] = Field(default_factory=list)
    open_questions: list[EvidencePoint] = Field(default_factory=list)
    participants: list[str] = Field(default_factory=list)


class MeetingNotesRequest(APIModel):
    model: str | None = Field(default=None, min_length=1, max_length=120)
    regenerate: bool = False


class MeetingNotesJobResponse(APIModel):
    meeting_id: str
    job_id: str | None = None
    status: str
    artifact_id: str | None = None
    generated_by: str | None = None
    error_code: str | None = None


class MeetingNotesResponse(APIModel):
    meeting_id: str
    artifact_id: str
    generated_by: str
    notes: MeetingNotes


class Speaker(APIModel):
    speaker_id: str
    label: str
    speaking_seconds: float = Field(ge=0)


class TranscriptSegment(APIModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str
    speaker_id: str | None = None


class DiarizationResult(APIModel):
    speakers: list[Speaker] = Field(default_factory=list)
    segments: list[TranscriptSegment] = Field(default_factory=list)
    provider: str
    model: str
