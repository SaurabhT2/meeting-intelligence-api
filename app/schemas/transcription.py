from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import Field, computed_field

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


class TranscriptionProgress(APIModel):
    """Stable cross-client lifecycle contract for a transcription job."""

    stage: str
    percent: int | None = None
    heartbeat_at: datetime
    terminal: bool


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

    @computed_field
    @property
    def progress(self) -> TranscriptionProgress:
        stage_by_status = {
            TranscriptionStatus.UPLOAD_PENDING: "uploading",
            TranscriptionStatus.QUEUED: "queued",
            TranscriptionStatus.PROCESSING: "processing",
            TranscriptionStatus.SUCCEEDED: "completed",
            TranscriptionStatus.FAILED: "failed",
            TranscriptionStatus.CANCELLED: "cancelled",
        }
        terminal = self.status in {
            TranscriptionStatus.SUCCEEDED,
            TranscriptionStatus.FAILED,
            TranscriptionStatus.CANCELLED,
        }
        percent = (
            100
            if self.status == TranscriptionStatus.SUCCEEDED
            else 0
            if self.status == TranscriptionStatus.QUEUED
            else None
        )
        return TranscriptionProgress(
            stage=stage_by_status[self.status],
            percent=percent,
            heartbeat_at=self.updated_at,
            terminal=terminal,
        )


class UploadSession(APIModel):
    job: TranscriptionJob
    upload_url: str
    upload_token: str
    object_path: str
    method: str = "PUT"
    expires_in_seconds: int = 7200
    audio_object_exists: bool = False
