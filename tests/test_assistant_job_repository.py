import json

import httpx

from app.jobs.assistant_job_repository import MeetingAssistantJobRepository


def test_enqueue_persists_owner_scope_and_meeting_ids():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.path.endswith("/rpc/enqueue_meeting_assistant_job")
        payload = json.loads(request.content)
        assert payload["p_owner_id"] == "owner-1"
        assert payload["p_meeting_ids"] == ["meeting-1", "meeting-2"]
        assert payload["p_question"] == "What did we decide?"
        return httpx.Response(200, json=[{"id": "job-1", "status": "queued"}])

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    result = repository.enqueue(
        "owner-1", ["meeting-1", "meeting-2"], "What did we decide?"
    )
    assert result["id"] == "job-1"
    assert len(calls) == 1


def test_job_status_is_scoped_to_owner():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.params["owner_id"] == "eq.owner-2"
        assert request.url.params["id"] == "eq.job-2"
        return httpx.Response(200, json=[{"id": "job-2", "status": "succeeded"}])

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    assert repository.get("owner-2", "job-2")["status"] == "succeeded"
