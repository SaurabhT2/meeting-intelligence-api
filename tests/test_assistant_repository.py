import json

import httpx

from app.jobs.assistant_repository import AssistantRepository


def test_saved_answers_are_always_scoped_to_the_authenticated_owner():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "POST":
            payload = json.loads(request.content)
            assert payload["owner_id"] == "owner-1"
            return httpx.Response(
                201,
                json=[{"id": "answer-1", **payload}],
            )
        if request.method == "GET":
            assert request.url.params["owner_id"] == "eq.owner-1"
            return httpx.Response(200, json=[])
        if request.method == "DELETE":
            assert request.url.params["owner_id"] == "eq.owner-1"
            return httpx.Response(200, json=[{"id": "answer-1"}])
        return httpx.Response(405)

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = AssistantRepository("https://supabase.local", "service-role", client=client)

    saved = repository.save(
        "owner-1",
        {
            "title": "Saved answer",
            "question": "What was agreed?",
            "answer": "The pilot ships Friday.",
            "source_meeting_ids": ["meeting-1"],
            "citations": [{"meeting_id": "meeting-1", "quote": "ships Friday"}],
            "confidence": "high",
        },
    )
    assert saved["id"] == "answer-1"
    assert repository.list_saved("owner-1") == []
    assert repository.delete("owner-1", "answer-1") is True
    assert [request.method for request in calls] == ["POST", "GET", "DELETE"]


def test_foreign_owner_cannot_list_or_delete_a_saved_answer():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.params["owner_id"] == "eq.owner-2"
        if request.method == "GET":
            return httpx.Response(200, json=[])
        if request.method == "DELETE":
            return httpx.Response(200, json=[])
        return httpx.Response(405)

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = AssistantRepository("https://supabase.local", "service-role", client=client)

    assert repository.list_saved("owner-2") == []
    assert repository.delete("owner-2", "answer-owned-by-owner-1") is False
    assert [request.method for request in calls] == ["GET", "DELETE"]
