import httpx
import pytest

from app.schemas.meeting_notes import MeetingNotes
from app.services.meeting_notes import MeetingNotesService


def _response(title: str, summary: str, point: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": (
                            '{"title":"' + title + '","executive_summary":"' + summary + '",'
                            '"key_points":[{"text":"' + point + '","start_seconds":12}],'
                            '"decisions":[],"action_items":[],"open_questions":[],'
                            '"participants":["Speaker 1"]}'
                        )
                    }
                }
            ]
        },
    )


def test_meeting_notes_client_parses_structured_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer local-key"
        payload = __import__("json").loads(request.content)
        assert payload["model"] == "qwen2.5:7b-instruct"
        assert "transcript" in payload["messages"][1]["content"].lower()
        return _response("Planning", "Agreed plan", "Ship pilot")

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


def test_long_meeting_is_chunked_and_merged_without_duplicate_evidence() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _response(
            "Planning",
            f"Summary {calls}",
            "Shared key point" if calls == 1 else f"Point {calls}",
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    transcript = "First section " * 100 + " Second section " * 100

    notes, model = service.generate_chunked(
        transcript,
        chunk_chars=1000,
        max_chunks=10,
    )

    assert calls > 1
    assert model == "test-model"
    assert notes.title == "Planning"
    assert len(notes.key_points) == calls
    assert notes.participants == ["Speaker 1"]


def test_long_meeting_preserves_timestamps_and_speaker_segments() -> None:
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = __import__("json").loads(request.content)
        captured.append(payload["messages"][1]["content"])
        return _response("Meeting", "Summary", f"Point {len(captured)}")

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    segments = [
        {
            "start": float(index * 10),
            "end": float(index * 10 + 5),
            "text": "Discussion " * 30,
            "speaker_id": "speaker_1",
        }
        for index in range(8)
    ]

    service.generate_chunked(
        "Discussion " * 240,
        segments=segments,
        speakers=[{"speaker_id": "speaker_1", "label": "Speaker 1"}],
        chunk_chars=1000,
        max_chunks=10,
    )

    assert len(captured) > 1
    assert all("speaker_1" in prompt for prompt in captured)
    assert all("Timestamped segments" in prompt for prompt in captured)


def test_chunk_limit_fails_closed() -> None:
    service = MeetingNotesService("http://local/v1", "model")
    with pytest.raises(ValueError, match="chunk limit"):
        service.generate_chunked("word " * 10000, chunk_chars=1000, max_chunks=1)
