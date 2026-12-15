import httpx

from app.meeting_capture.repository import MeetingCaptureRepository


def test_transcript_ingestion_uses_owner_scoped_rpc() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"meeting_id": "meeting-1", "transcript_id": "transcript-1", "replayed": False}],
        )

    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingCaptureRepository("https://supabase.example", "service-role-test", client)

    result = repository.ingest_transcript("owner-1", "artifact-1", "Meeting transcript")

    assert result["meeting_id"] == "meeting-1"
    assert result["transcript_id"] == "transcript-1"
    assert requests[0].url.path == "/rest/v1/rpc/ingest_meeting_capture_transcript"
    assert requests[0].headers["Authorization"] == "Bearer service-role-test"
