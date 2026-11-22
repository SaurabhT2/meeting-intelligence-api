import httpx
import pytest

from app.schemas.meeting_notes import MeetingNotes
from app.services.meeting_notes import MeetingNotesService


def test_meeting_notes_client_parses_structured_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer local-key"
        payload = __import__("json").loads(request.content)
        assert payload["model"] == "qwen2.5:7b-instruct"
        assert "transcript" in payload["messages"][1]["content"].lower()
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                '{"title":"Planning","executive_summary":"Agreed plan",'
                                '"key_points":[{"text":"Ship pilot","start_seconds":12}],'
                                '"decisions":[],"action_items":[],"open_questions":[],'
                                '"participants":["Speaker 1"]}'
                            )
                        }
                    }
                ]
            },
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService(
        "http://local/v1",
        "qwen2.5:7b-instruct",
        api_key="local-key",
        client=client,
    )

    notes, model = service.generate(
        "We agreed to ship the pilot.",
        speakers=[{"label": "Speaker 1"}],
    )

    assert isinstance(notes, MeetingNotes)
    assert notes.title == "Planning"
    assert notes.key_points[0].start_seconds == 12
    assert model == "qwen2.5:7b-instruct"


def test_meeting_notes_rejects_empty_transcript() -> None:
    service = MeetingNotesService("http://local/v1", "model")
    with pytest.raises(ValueError, match="non-empty transcript"):
        service.generate("   ")
