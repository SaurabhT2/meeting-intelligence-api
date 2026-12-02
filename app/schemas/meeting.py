from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.schemas.common import APIModel


class OfflineMeetingSyncRequest(APIModel):
    client_event_id: UUID
    device_id: str = Field(min_length=1, max_length=200)
    title: str = Field(default="Untitled meeting", max_length=500)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    transcript: str = Field(min_length=1)
    language: str | None = Field(default=None, max_length=32)
    model: str | None = Field(default=None, max_length=100)


class MeetingSyncResponse(APIModel):
    meeting_id: UUID
    transcript_id: UUID
    replayed: bool


class MeetingDetail(APIModel):
    meeting_id: UUID
    title: str
    source: str
    started_at: datetime | None = None
    ended_at: datetime | None = None
    transcript_id: UUID | None = None
    transcript: str | None = None
    language: str | None = None
    model: str | None = None
    segments: list[dict] = Field(default_factory=list)
    speakers: list[dict] = Field(default_factory=list)
    diarization_provider: str | None = None
    diarization_model: str | None = None
    created_at: datetime


class SpeakerLabelUpdate(APIModel):
    display_name: str = Field(min_length=1, max_length=60)


class LiveSessionFinalTranscriptRequest(APIModel):
    transcript_id: UUID
