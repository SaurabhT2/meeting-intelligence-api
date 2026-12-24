from __future__ import annotations

import json
from datetime import datetime

import httpx

from app.jobs.library_repository import LibraryRepository

OWNER = "11111111-1111-4111-8111-111111111111"
MEETING = "22222222-2222-4222-8222-222222222222"


def test_meeting_audio_paths_include_owner_scoped_jobs_and_clips():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/meetings"):
            return httpx.Response(200, json=[{"id": MEETING}])
        if request.url.path.endswith("/transcription_jobs"):
            return httpx.Response(200, json=[{"audio_object_path": f"{OWNER}/source.m4a"}])
        if request.url.path.endswith("/meeting_audio_clips"):
            return httpx.Response(
                200,
                json=[
                    {"object_path": f"{OWNER}/clips/highlight.m4a"},
                    {"object_path": f"{OWNER}/source.m4a"},
                ],
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LibraryRepository("https://supabase.test", "service-role-test", client=client)

    assert repository.get_meeting_audio_paths(OWNER, MEETING) == [
        f"{OWNER}/source.m4a",
        f"{OWNER}/clips/highlight.m4a",
    ]
    assert [request.url.path.rsplit("/", 1)[-1] for request in requests] == [
        "meetings",
        "transcription_jobs",
        "meeting_audio_clips",
    ]
    for request in requests:
        assert request.url.params.get("owner_id") == f"eq.{OWNER}"
    for request in requests[1:]:
        assert request.url.params.get("meeting_id") == f"eq.{MEETING}"

    client.close()


def test_delete_meeting_also_removes_transcription_job_history():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "DELETE" and request.url.path.endswith("/meetings"):
            return httpx.Response(200, json=[{"id": MEETING}])
        if request.method == "DELETE" and request.url.path.endswith("/transcription_jobs"):
            return httpx.Response(204)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LibraryRepository("https://supabase.test", "service-role-test", client=client)

    assert repository.delete_meeting(OWNER, MEETING) is True
    assert [request.url.path.rsplit("/", 1)[-1] for request in requests] == [
        "meetings",
        "transcription_jobs",
    ]
    for request in requests:
        if request.url.path.endswith("/meetings"):
            assert request.url.params.get("id") == f"eq.{MEETING}"
        assert request.url.params.get("owner_id") == f"eq.{OWNER}"
    assert requests[1].url.params.get("meeting_id") == f"eq.{MEETING}"

    client.close()


def test_meeting_photo_paths_are_owner_and_meeting_scoped():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "GET"
        assert request.url.path.endswith("/meeting_photo_attachments")
        return httpx.Response(
            200,
            json=[
                {"object_path": f"{OWNER}/{MEETING}/photos/one.jpg"},
                {"object_path": None},
                {"object_path": ""},
            ],
        )

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LibraryRepository("https://supabase.test", "service-role-test", client=client)

    assert repository.get_meeting_photo_paths(OWNER, MEETING) == [
        f"{OWNER}/{MEETING}/photos/one.jpg"
    ]
    assert requests[0].url.params.get("owner_id") == f"eq.{OWNER}"
    assert requests[0].url.params.get("meeting_id") == f"eq.{MEETING}"
    assert requests[0].url.params.get("select") == "object_path"
    client.close()


def test_get_meetings_between_uses_owner_scoped_period_rpc():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "POST"
        assert request.url.path.endswith("/rpc/get_owner_meetings_in_period")
        return httpx.Response(
            200,
            json={
                "meeting_count": 2,
                "meetings": [
                    {"id": MEETING, "title": "Product review"},
                ],
            },
        )

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LibraryRepository("https://supabase.test", "service-role-test", client=client)
    start = "2026-12-14T00:00:00+05:30"
    end = "2026-12-15T00:00:00+05:30"

    result = repository.get_meetings_between(
        OWNER,
        datetime.fromisoformat(start),
        datetime.fromisoformat(end),
        limit=1000,
    )

    assert result["meeting_count"] == 2
    assert result["meetings"][0]["id"] == MEETING
    payload = json.loads(requests[0].content)
    assert payload == {
        "p_owner_id": OWNER,
        "p_start": start,
        "p_end": end,
        "p_limit": 1000,
    }
    client.close()
