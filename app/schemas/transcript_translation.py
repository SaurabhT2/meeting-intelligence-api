from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.schemas.common import APIModel


SUPPORTED_TRANSLATION_LANGUAGES = {
    "ar": "Arabic",
    "bn": "Bengali",
    "de": "German",
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "gu": "Gujarati",
    "hi": "Hindi",
    "it": "Italian",
    "ja": "Japanese",
    "kn": "Kannada",
    "ko": "Korean",
    "ml": "Malayalam",
    "mr": "Marathi",
    "pa": "Punjabi",
    "pt": "Portuguese",
    "ru": "Russian",
    "ta": "Tamil",
    "te": "Telugu",
    "ur": "Urdu",
    "zh": "Chinese",
}


class TranscriptTranslationCreate(APIModel):
    transcript_id: UUID
    target_language: str = Field(min_length=2, max_length=5)


class TranscriptTranslationResponse(APIModel):
    translation_id: UUID
    meeting_id: UUID
    transcript_id: UUID
    source_language: str
    target_language: str
    status: str
    model: str
    translated_text: str | None = None
    translated_segments: list[dict] = Field(default_factory=list)
    error_code: str | None = None
    created_at: datetime
    updated_at: datetime
