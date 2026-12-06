import pytest
from pydantic import ValidationError

from app.schemas.meeting_notes import MeetingNotesRequest


def test_notes_request_defaults_to_professional_and_transcript_language():
    request = MeetingNotesRequest()
    assert request.tone == "professional"
    assert request.output_language == "auto"


@pytest.mark.parametrize("tone", ["professional", "concise", "warm", "executive"])
def test_notes_request_accepts_supported_tones(tone: str):
    assert MeetingNotesRequest(tone=tone).tone == tone


@pytest.mark.parametrize("language", ["auto", "en", "hi", "zh", "ja", "ko"])
def test_notes_request_accepts_supported_output_languages(language: str):
    assert MeetingNotesRequest(output_language=language).output_language == language


def test_notes_request_rejects_unsupported_tone_and_language():
    with pytest.raises(ValidationError):
        MeetingNotesRequest(tone="sarcastic")
    with pytest.raises(ValidationError):
        MeetingNotesRequest(output_language="xx")
