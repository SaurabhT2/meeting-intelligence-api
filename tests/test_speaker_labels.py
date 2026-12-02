import json

import httpx

from app.jobs.supabase_repository import SupabaseJobRepository


def test_speaker_label_overrides_are_owner_scoped_and_merged_into_meeting_detail() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/meetings"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "meeting-1",
                        "title": "Planning",
                        "source": "android",
                        "created_at": "2026-12-02T00:00:00Z",
                    }
                ],
            )
        if request.url.path.endswith("/transcripts"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "transcript-1",
                        "content": "Hello",
                        "segments": [{"speaker_id": "speaker_1", "text": "Hello"}],
                        "speakers": [
                            {"speaker_id": "speaker_1", "label": "Speaker 1"},
                            {"speaker_id": "speaker_2", "label": "Speaker 2"},
                        ],
                    }
                ],
            )
        if request.url.path.endswith("/meeting_speaker_labels"):
            assert request.url.params["owner_id"] == "eq.owner-1"
            assert request.url.params["meeting_id"] == "eq.meeting-1"
            return httpx.Response(
                200,
                json=[
                    {
                        "speaker_id": "speaker_1",
                        "display_name": "Asha",
                    }
                ],
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    client = httpx.Client(
        base_url="http://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("http://supabase.local", "service-role", client)

    meeting = repository.get_meeting("owner-1", "meeting-1")

    assert meeting is not None
    assert meeting["speakers"] == [
        {"speaker_id": "speaker_1", "label": "Speaker 1", "display_name": "Asha"},
        {"speaker_id": "speaker_2", "label": "Speaker 2"},
    ]
    assert meeting["segments"] == [{"speaker_id": "speaker_1", "text": "Hello"}]
    assert all(call.headers["Authorization"] == "Bearer service-role" for call in calls)


def test_speaker_label_upsert_and_reset_use_meeting_and_owner_keys() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "POST":
            body = json.loads(request.content)
            assert {
                key: body[key] for key in ("owner_id", "meeting_id", "speaker_id", "display_name")
            } == {
                "owner_id": "owner-1",
                "meeting_id": "meeting-1",
                "speaker_id": "speaker_1",
                "display_name": "Asha",
            }
            assert body["updated_at"]
            assert request.url.params["on_conflict"] == "meeting_id,owner_id,speaker_id"
            assert "resolution=merge-duplicates" in request.headers["Prefer"]
            return httpx.Response(201, json=[body])
        if request.method == "DELETE":
            assert request.url.params["owner_id"] == "eq.owner-1"
            assert request.url.params["meeting_id"] == "eq.meeting-1"
            assert request.url.params["speaker_id"] == "eq.speaker_1"
            return httpx.Response(200, json=[{"speaker_id": "speaker_1"}])
        raise AssertionError(f"Unexpected request: {request.method}")

    client = httpx.Client(
        base_url="http://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("http://supabase.local", "service-role", client)

    saved = repository.set_speaker_label("owner-1", "meeting-1", "speaker_1", "Asha")
    deleted = repository.delete_speaker_label("owner-1", "meeting-1", "speaker_1")

    assert saved["display_name"] == "Asha"
    assert deleted is True
    assert [call.method for call in calls] == ["POST", "DELETE"]
