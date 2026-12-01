import json
from datetime import UTC, datetime

import httpx

from app.jobs.live_chunk_retention_repository import LiveChunkRetentionRepository


def make_repository(handler):
    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return LiveChunkRetentionRepository(
        "https://project.supabase.co",
        "service-role-secret",
        client,
    )


def test_closed_sessions_query_is_scoped_to_closed_and_before_cutoff():
    cutoff = datetime(2026, 11, 29, tzinfo=UTC)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/rest/v1/live_sessions"
        assert request.url.params["status"] == "eq.closed"
        assert request.url.params["closed_at"] == f"lt.{cutoff.isoformat()}"
        assert request.url.params["final_transcript_id"] == "not.is.null"
        assert request.url.params["final_transcript_marked_at"] == f"lt.{cutoff.isoformat()}"
        assert request.url.params["offset"] == "0"
        return httpx.Response(200, json=[{"id": "session-1", "closed_at": cutoff.isoformat()}])

    rows = make_repository(handler).closed_sessions_before(cutoff)

    assert rows[0]["id"] == "session-1"


def test_terminal_chunk_paths_refuse_sessions_with_pending_chunks():
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json=[
                {"audio_object_path": "live/user/session/0.aac", "status": "succeeded"},
                {"audio_object_path": "live/user/session/1.aac", "status": "processing"},
            ],
        )

    assert make_repository(handler).terminal_chunk_paths("session-1") is None
    assert calls == 1


def test_terminal_chunk_paths_returns_all_terminal_objects():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"audio_object_path": "live/user/session/0.aac", "status": "succeeded"},
                {"audio_object_path": "live/user/session/1.aac", "status": "failed"},
            ],
        )

    paths = make_repository(handler).terminal_chunk_paths("session-1")

    assert paths == [
        "live/user/session/0.aac",
        "live/user/session/1.aac",
    ]


def test_has_chunk_record_checks_exact_storage_path():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/live_chunks"
        assert request.url.params["audio_object_path"] == "eq.live/user/session/0.aac"
        return httpx.Response(200, json=[{"session_id": "session-1"}])

    assert make_repository(handler).has_chunk_record("live/user/session/0.aac") is True


def test_mark_final_transcript_calls_server_only_marker_rpc() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/rest/v1/rpc/mark_live_session_final_transcript"
        assert request.headers["apikey"] == "service-role-secret"
        assert json.loads(request.content) == {
            "p_session_id": "session-1",
            "p_transcript_id": "transcript-1",
        }
        return httpx.Response(200, json=[{"session_id": "session-1"}])

    repository = make_repository(handler)

    assert repository.mark_final_transcript("session-1", "transcript-1") is True
