from datetime import datetime
from enum import StrEnum

from pydantic import Field

from app.schemas.common import APIModel


class TranscriptionStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TranscriptionSource(StrEnum):
    ANDROID_UPLOAD = "android_upload"
    WEB_UPLOAD = "web_upload"
    ANDROID_OFFLINE = "android_offline"


class TranscriptionCreate(APIModel):
    """Metadata contract for a future asynchronous transcription request.

    Binary audio transfer and persistence are intentionally out of scope for W0.1.
    """

    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    source: TranscriptionSource
    language: str | None = Field(default=None, max_length=32)
    model: str | None = Field(default=None, max_length=100)


class TranscriptionJob(APIModel):
    job_id: str
    status: TranscriptionStatus
    source: TranscriptionSource
    created_at: datetime
    updated_at: datetime
    provider: str | None = None
    error_code: str | None = None
