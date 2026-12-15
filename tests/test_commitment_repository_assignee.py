import httpx

from app.jobs.commitment_repository import CommitmentRepository


def _repository(responder):
    client = httpx.Client(
        base_url="https://example.supabase.co/rest/v1",
        transport=httpx.MockTransport(responder),
    )
    return CommitmentRepository("https://example.supabase.co", "service-role-test", client)





def test_list_for_meetings_can_opt_in_to_suggested_items_without_changing_default():
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[], request=request)

    repository = _repository(responder)
    try:
        repository.list_for_meetings(
            "owner-a",
            ["00000000-0000-0000-0000-000000000001"],
            include_suggested=True,
        )
        repository.list_for_meetings(
            "owner-a",
            ["00000000-0000-0000-0000-000000000001"],
        )
    finally:
        repository._client.close()

    assert requests[0].url.params["review_state"] == "in.(confirmed,suggested)"
    assert requests[1].url.params["review_state"] == "eq.confirmed"


def test_list_open_commitments_can_opt_in_to_suggested_items_without_changing_default():
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[], request=request)

    repository = _repository(responder)
    try:
        repository.list_open_commitments("owner-a", include_suggested=True)
        repository.list_open_commitments("owner-a")
    finally:
        repository._client.close()

    assert requests[0].url.params["review_state"] == "in.(confirmed,suggested)"
    assert requests[1].url.params["review_state"] == "eq.confirmed"

