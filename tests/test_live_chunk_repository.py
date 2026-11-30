import json

import httpx

from app.jobs.live_chunk_repository import LiveChunkRepository


def make_repository(handler):
    client = httpx.Client(
        base_url="https://whisper.example.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return LiveChunkRepository(
        "https://whisper.example.supabase.co",
        "service-role-test-key",
        client=client,
    )


def test_claim_next_calls_ordered_live_chunk_rpc_and_parses_claim() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/rest/v1/rpc/claim_live_chunk"
        assert request.headers["apikey"] == "service-role-test-key"
        assert json.loads(request.content) == {
            "p_worker_id": "live-test",
            "p_lease_seconds": 300,
        }
        return httpx.Response(
            200,
            json=[
                {
                    "session_id": "session-1",
                    "chunk_index": 2,
                    "owner_id": "owner-1",
                    "audio_object_path": "live/owner-1/session-1/2.aac",
                    "start_seconds": 60,
                    "duration_seconds": 30,
                    "attempt_count": 1,
                    "max_attempts": 3,
                    "language": "en",
                    "requested_model": "large-v3",
                    "previous_text": "previous words",
                }
            ],
        )

    claimed = make_repository(handler).claim_next("live-test", 300)

    assert claimed is not None
    assert claimed.session_id == "session-1"
    assert claimed.chunk_index == 2
    assert claimed.start_seconds == 60.0
    assert claimed.previous_text == "previous words"


def test_claim_next_returns_none_when_queue_is_empty() -> None:
    repository = make_repository(lambda _request: httpx.Response(200, json=[]))
    assert repository.claim_next("live-test", 300) is None


def test_complete_uses_lease_guarded_rpc_contract() -> None:
    from app.jobs.live_chunk_repository import ClaimedLiveChunk

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/rpc/complete_live_chunk"
        payload = json.loads(request.content)
        assert payload["p_session_id"] == "session-1"
        assert payload["p_chunk_index"] == 4
        assert payload["p_worker_id"] == "live-test"
        assert payload["p_text"] == "hello"
        assert payload["p_segments"][0]["start"] == 120.5
        return httpx.Response(200, json=[{"session_id": "session-1"}])

    claimed = ClaimedLiveChunk(
        session_id="session-1",
        chunk_index=4,
        owner_id="owner-1",
        audio_object_path="live/owner-1/session-1/4.aac",
        start_seconds=120,
        duration_seconds=30,
        attempt_count=1,
        max_attempts=3,
        language="en",
        requested_model="large-v3",
        previous_text=None,
    )
    make_repository(handler).complete(
        claimed,
        "live-test",
        {"text": "hello", "language": "en", "language_probability": 0.99},
        [{"start": 120.5, "end": 122.0, "text": "hello"}],
    )


def test_complete_raises_when_rpc_returns_no_claimed_row() -> None:
    import pytest

    from app.jobs.live_chunk_repository import ClaimedLiveChunk, LiveChunkLeaseLost

    claimed = ClaimedLiveChunk(
        session_id="session-1",
        chunk_index=4,
        owner_id="owner-1",
        audio_object_path="live/owner-1/session-1/4.aac",
        start_seconds=120,
        duration_seconds=30,
        attempt_count=1,
        max_attempts=3,
        language="en",
        requested_model=None,
        previous_text=None,
    )
    repository = make_repository(lambda _request: httpx.Response(200, json=[]))

    with pytest.raises(LiveChunkLeaseLost):
        repository.complete(claimed, "live-test", {"text": ""}, [])
