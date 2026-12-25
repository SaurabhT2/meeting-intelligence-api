from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PrivacyRetentionPreferences(BaseModel):
    model_config = ConfigDict(frozen=True)

    audio_retention_days: int = Field(default=90, ge=1, le=365)
    transcript_retention_days: int = Field(default=90, ge=1, le=365)
    embedding_retention_days: int = Field(default=90, ge=1, le=365)
    updated_at: datetime | None = None
    enforcement_enabled: bool = False


class PrivacyRetentionPreferencesUpdate(BaseModel):
    audio_retention_days: int = Field(default=90, ge=1, le=365)
    transcript_retention_days: int = Field(default=90, ge=1, le=365)
    embedding_retention_days: int = Field(default=90, ge=1, le=365)


class AccountDeletionRequest(BaseModel):
    confirmation: Literal["DELETE MY ACCOUNT"]
