import json

import httpx

from app.jobs.executive_memory_repository import ExecutiveMemoryRepository


def test_relationship_queries_are_owner_scoped() -> None:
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
        assert repository.list_relationships("owner-a", "entity-a", 10) == []
    finally:
        client.close()

    request = requests[0]
    assert request.url.params["owner_id"] == "eq.owner-a"
    assert request.url.params["or"] == (
        "(source_entity_id.eq.entity-a,target_entity_id.eq.entity-a)"
    )
    assert request.url.params["limit"] == "10"


def test_timeline_entity_filter_uses_owner_scoped_link_lookup() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/interaction_timeline_entities"):
            return httpx.Response(200, json=[{"timeline_id": "timeline-a"}])
        return httpx.Response(200, json=[{"id": "timeline-a"}])

    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = ExecutiveMemoryRepository(
        "https://supabase.example", "service-role-test-key", client=client
    )
    try:
        rows = repository.list_timeline("owner-a", "entity-a", 5)
    finally:
        client.close()

    assert rows == [{"id": "timeline-a"}]
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["entity_id"] == "eq.entity-a"
    assert requests[1].url.params["owner_id"] == "eq.owner-a"
    assert requests[1].url.params["id"] == "in.(timeline-a)"
