import json

import httpx

from app.jobs.privacy_repository import PrivacyRepository


def test_live_audio_candidates_are_owner_scoped_and_paginated():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "session_id": "11111111-1111-4111-8111-111111111111",
                    "chunk_index": 2,
                    "owner_id": "owner-a",
                    "created_at": "2026-01-01T00:00:00Z",
                    "audio_object_path": "owner-a/live/2.wav",
                    "audio_object_deleted_at": None,
                }
            ],
        )

    client = httpx.Client(
        base_url="https://supabase.invalid/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = PrivacyRepository("https://supabase.invalid", "service-role", client)
    try:
        rows = repository.list_live_audio_candidates(
            after_session_id="11111111-1111-4111-8111-111111111111",
            after_chunk_index=1,
            limit=50,
        )
        assert rows[0]["owner_id"] == "owner-a"
        assert seen[0].url.path == "/rest/v1/live_chunks"
        assert seen[0].url.params["audio_object_deleted_at"] == "is.null"
        assert seen[0].url.params["limit"] == "50"
        assert "chunk_index.gt.1" in seen[0].url.params["or"]
    finally:
        repository.close()


def test_live_audio_deletion_marker_is_owner_and_chunk_scoped():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    client = httpx.Client(
        base_url="https://supabase.invalid/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = PrivacyRepository("https://supabase.invalid", "service-role", client)
    try:
        repository.mark_live_chunk_audio_deleted("owner-a", "session-a", 3)
        request = seen[0]
        assert request.method == "PATCH"
        assert request.url.params["owner_id"] == "eq.owner-a"
        assert request.url.params["session_id"] == "eq.session-a"
        assert request.url.params["chunk_index"] == "eq.3"
        assert json.loads(request.content)["audio_object_deleted_at"]
    finally:
        repository.close()


def test_transcript_expiry_scrubs_duplicate_job_result_and_initial_prompt():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    client = httpx.Client(
        base_url="https://supabase.invalid/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = PrivacyRepository("https://supabase.invalid", "service-role", client)
    try:
        repository.delete_transcript("owner-a", "transcript-a")
        assert len(seen) == 2
        assert seen[0].method == "PATCH"
        assert seen[0].url.path == "/rest/v1/transcription_jobs"
        assert seen[0].url.params["owner_id"] == "eq.owner-a"
        assert json.loads(seen[0].content) == {"result": None, "initial_prompt": None}
        assert seen[1].method == "DELETE"
        assert seen[1].url.path == "/rest/v1/transcripts"
        assert seen[1].url.params["id"] == "eq.transcript-a"
    finally:
        repository.close()
