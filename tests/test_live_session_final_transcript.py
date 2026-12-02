import json

import httpx

from app.jobs.supabase_repository import SupabaseJobRepository


def make_repository(handler):
    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return SupabaseJobRepository(
        "https://project.supabase.co",
        "service-role-secret",
        client,
    )


def test_final_transcript_marker_validates_owner_meeting_and_final_transcript():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET" and request.url.path == "/rest/v1/live_sessions":
            assert request.url.params["id"] == "eq.session-1"
            assert request.url.params["owner_id"] == "eq.owner-1"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "session-1",
                        "owner_id": "owner-1",
                        "status": "closed",
                        "final_transcript_id": None,
                    }
                ],
            )
        if request.method == "GET" and request.url.path == "/rest/v1/transcripts":
            assert request.url.params["id"] == "eq.transcript-1"
            assert request.url.params["owner_id"] == "eq.owner-1"
            assert request.url.params["meeting_id"] == "eq.meeting-1"
            assert request.url.params["is_final"] == "eq.true"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "transcript-1",
                        "owner_id": "owner-1",
                        "meeting_id": "meeting-1",
                        "is_final": True,
                    }
                ],
            )
        if (
            request.method == "POST"
            and request.url.path == "/rest/v1/rpc/mark_live_session_final_transcript"
        ):
            assert request.headers["apikey"] == "service-role-secret"
            assert json.loads(request.content) == {
                "p_session_id": "session-1",
                "p_transcript_id": "transcript-1",
            }
            return httpx.Response(200, json=[{"session_id": "session-1"}])
        return httpx.Response(404)

    repository = make_repository(handler)

    result = repository.mark_live_session_final_transcript(
        "owner-1", "meeting-1", "session-1", "transcript-1"
    )

    assert result == "marked"
    assert len(calls) == 3


def test_final_transcript_marker_refuses_open_session():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/v1/live_sessions":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "session-1",
                        "owner_id": "owner-1",
                        "status": "recording",
                        "final_transcript_id": None,
                    }
                ],
            )
        if request.url.path == "/rest/v1/transcripts":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "transcript-1",
                        "owner_id": "owner-1",
                        "meeting_id": "meeting-1",
                        "is_final": True,
                    }
                ],
            )
        raise AssertionError("The marker RPC must not run for an open session.")

    result = make_repository(handler).mark_live_session_final_transcript(
        "owner-1", "meeting-1", "session-1", "transcript-1"
    )

    assert result == "not_closed"


def test_final_transcript_marker_is_idempotent_for_the_same_transcript():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/rest/v1/live_sessions":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "session-1",
                        "owner_id": "owner-1",
                        "status": "closed",
                        "final_transcript_id": "transcript-1",
                    }
                ],
            )
        if request.url.path == "/rest/v1/transcripts":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "transcript-1",
                        "owner_id": "owner-1",
                        "meeting_id": "meeting-1",
                        "is_final": True,
                    }
                ],
            )
        raise AssertionError("The idempotent path must not call the marker RPC.")

    result = make_repository(handler).mark_live_session_final_transcript(
        "owner-1", "meeting-1", "session-1", "transcript-1"
    )

    assert result == "marked"
    assert len(calls) == 2


def test_final_transcript_marker_hides_foreign_or_wrong_meeting_transcripts():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/rest/v1/live_sessions":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "session-1",
                        "owner_id": "owner-1",
                        "status": "closed",
                        "final_transcript_id": None,
                    }
                ],
            )
        if request.url.path == "/rest/v1/transcripts":
            assert request.url.params["owner_id"] == "eq.owner-1"
            assert request.url.params["meeting_id"] == "eq.meeting-1"
            return httpx.Response(200, json=[])
        raise AssertionError("A foreign transcript must never reach the marker RPC.")

    result = make_repository(handler).mark_live_session_final_transcript(
        "owner-1", "meeting-1", "session-1", "foreign-transcript"
    )

    assert result == "not_found"
    assert len(calls) == 2
