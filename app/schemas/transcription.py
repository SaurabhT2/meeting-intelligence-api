from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import Field

from app.schemas.common import APIModel


class TranscriptionStatus(StrEnum):
    UPLOAD_PENDING = "upload_pending"
    QUEUED = "queued"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TranscriptionSource(StrEnum):
    ANDROID_UPLOAD = "android_upload"
    IOS_UPLOAD = "ios_upload"
    WEB_UPLOAD = "web_upload"
    ANDROID_OFFLINE = "android_offline"


class TranscriptionCreate(APIModel):
    """Metadata contract for a server-side transcription request."""

    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    source: TranscriptionSource
    language: str | None = Field(default=None, max_length=32)
    model: str | None = Field(default=None, max_length=100)
    initial_prompt: str | None = Field(default=None, max_length=2000)


class TranscriptionJob(APIModel):
    job_id: str
    status: TranscriptionStatus
    source: TranscriptionSource
    created_at: datetime
    updated_at: datetime
    provider: str | None = None
    error_code: str | None = None
    meeting_id: UUID | None = None
    transcript_id: UUID | None = None
    language: str | None = None
    requested_model: str | None = None
    initial_prompt: str | None = None


class UploadSession(APIModel):
    job: TranscriptionJob
    upload_url: str
    upload_token: str
    object_path: str
    method: str = "PUT"
    expires_in_seconds: int = 7200
