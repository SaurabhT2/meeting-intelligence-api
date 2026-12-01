import json

import httpx

from app.jobs.executive_memory_repository import ExecutiveMemoryRepository


def test_create_decision_uses_atomic_rpc_and_authenticated_owner() -> None:
    requests: list[httpx.Request] = []
    expected = {"id": "decision-1", "owner_id": "owner-a", "current_revision": 1}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=expected)

    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = ExecutiveMemoryRepository(
        "https://supabase.example", "service-role-test-key", client=client
    )
    try:
        result = repository.create_decision(
            "owner-a",
            {"title": "Launch scope", "decision_text": "Launch in two regions."},
        )
    finally:
        client.close()

    assert result == expected
    assert requests[0].url.path == "/rest/v1/rpc/create_memory_decision"
    payload = json.loads(requests[0].content)
    assert payload["p_owner_id"] == "owner-a"
    assert payload["p_title"] == "Launch scope"


def test_append_decision_revision_uses_expected_revision_rpc() -> None:
    requests: list[httpx.Request] = []
    expected = {"id": "decision-1", "owner_id": "owner-a", "current_revision": 2}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=expected)

    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = ExecutiveMemoryRepository(
        "https://supabase.example", "service-role-test-key", client=client
    )
    try:
        result = repository.append_decision_revision(
            "owner-a",
            "decision-1",
            {"expected_revision": 1, "status": "reversed", "change_note": "Reversed by review."},
        )
    finally:
        client.close()

    assert result == expected
    assert requests[0].url.path == "/rest/v1/rpc/append_memory_decision_revision"
    payload = json.loads(requests[0].content)
    assert payload["p_owner_id"] == "owner-a"
    assert payload["p_decision_id"] == "decision-1"
    assert payload["p_expected_revision"] == 1
    assert payload["p_status"] == "reversed"


def test_list_decision_revisions_filters_by_owner_and_decision() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = ExecutiveMemoryRepository(
        "https://supabase.example", "service-role-test-key", client=client
    )
    try:
        assert repository.list_decision_revisions("owner-a", "decision-1") == []
    finally:
        client.close()

    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["decision_id"] == "eq.decision-1"
    assert requests[0].url.params["order"] == "revision_number.asc"
