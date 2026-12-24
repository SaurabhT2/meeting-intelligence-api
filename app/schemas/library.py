from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator

from app.schemas.common import APIModel


class MeetingSearchResult(APIModel):
    meeting_id: UUID
    title: str
    snippet: str
    rank: float
    created_at: datetime


class MeetingMarkCreate(APIModel):
    start_seconds: float = Field(ge=0)
    kind: Literal["bookmark", "highlight"] = "bookmark"
    label: str | None = Field(default=None, max_length=160)
    note: str | None = Field(default=None, max_length=2000)


class MeetingMark(APIModel):
    id: UUID
    owner_id: UUID
    meeting_id: UUID
    start_seconds: float
    kind: Literal["bookmark", "highlight"]
    label: str | None = None
    note: str | None = None
    created_at: datetime


class HumanNoteCreate(APIModel):
    start_seconds: float | None = Field(default=None, ge=0)
    body: str = Field(min_length=1, max_length=10000)


class HumanNote(APIModel):
    id: UUID
    owner_id: UUID
    meeting_id: UUID
    start_seconds: float | None = None
    body: str
    created_at: datetime
    updated_at: datetime


class ActionItemCreate(APIModel):
    meeting_id: UUID
    text: str = Field(min_length=1, max_length=4000)
    assignee: str | None = Field(default=None, max_length=240)
    due_date: date | None = None
    evidence_start_seconds: float | None = Field(default=None, ge=0)


class ActionItemUpdate(APIModel):
    text: str | None = Field(default=None, min_length=1, max_length=4000)
    assignee: str | None = Field(default=None, max_length=240)
    due_date: date | None = None
    status: Literal["open", "done", "dropped"] | None = None


class ActionItem(APIModel):
    id: UUID
    owner_id: UUID
    meeting_id: UUID
    text: str
    assignee: str | None = None
    due_date: date | None = None
    status: Literal["open", "done", "dropped"]
    evidence_start_seconds: float | None = None
    carried_from: UUID | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class FolderCreate(APIModel):
    name: str = Field(min_length=1, max_length=120)


class MeetingFolder(APIModel):
    id: UUID
    owner_id: UUID
    name: str
    created_at: datetime


class FolderAssignmentUpdate(APIModel):
    folder_id: UUID | None = None


class TagCreate(APIModel):
    name: str = Field(min_length=1, max_length=60)
    color: str | None = Field(default=None, pattern="^#[0-9A-Fa-f]{6}$")


class MeetingTag(APIModel):
    id: UUID
    owner_id: UUID
    name: str
    color: str | None = None
    created_at: datetime


class TranscriptUpdate(APIModel):
    content: str = Field(min_length=1, max_length=640000)


class TranscriptUpdateResponse(APIModel):
    transcript_id: UUID
    updated_at: datetime


class MeetingIntelligencePreferences(APIModel):
    owner_id: UUID
    auto_generate_notes: bool = True
    default_template_id: UUID | None = None
    updated_at: datetime


class MeetingIntelligencePreferencesUpdate(APIModel):
    auto_generate_notes: bool
    default_template_id: UUID | None = None


class MeetingAudioDownload(APIModel):
    url: str
    expires_in_seconds: int


class AudioClipCreate(APIModel):
    id: UUID | None = None
    label: str = Field(min_length=1, max_length=160)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    content_type: Literal["audio/wav", "audio/mp4"] = "audio/wav"


class AudioClip(APIModel):
    id: UUID
    owner_id: UUID
    meeting_id: UUID
    label: str
    start_ms: int
    end_ms: int
    content_type: str
    status: Literal["upload_pending", "ready"]
    created_at: datetime
    updated_at: datetime
    download_url: str | None = None
    expires_in_seconds: int | None = None


class AudioClipUploadSession(APIModel):
    clip: AudioClip
    upload_url: str
    upload_token: str
    object_path: str
    method: str = "PUT"
    expires_in_seconds: int = 7200


class PhotoAttachmentCreate(APIModel):
    id: UUID | None = None
    filename: str = Field(min_length=1, max_length=255)
    content_type: Literal["image/jpeg", "image/png", "image/webp"]
    size_bytes: int = Field(gt=0, le=10_485_760)

    @field_validator("filename")
    @classmethod
    def validate_filename(cls, value: str) -> str:
        filename = value.strip()
        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or any(ord(character) < 32 for character in filename)
        ):
            raise ValueError("filename must be a plain file name.")
        return filename


class PhotoAttachment(APIModel):
    id: UUID
    owner_id: UUID
    meeting_id: UUID
    filename: str
    content_type: Literal["image/jpeg", "image/png", "image/webp"]
    size_bytes: int
    status: Literal["upload_pending", "ready"]
    created_at: datetime
    updated_at: datetime
    download_url: str | None = None
    expires_in_seconds: int | None = None


class PhotoAttachmentUploadSession(APIModel):
    photo: PhotoAttachment
    upload_url: str
    upload_token: str
    object_path: str
    method: str = "PUT"
    expires_in_seconds: int = 7200


class MeetingTitleUpdate(APIModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
