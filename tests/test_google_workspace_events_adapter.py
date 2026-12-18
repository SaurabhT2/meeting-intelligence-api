import httpx
import pytest

from app.meeting_capture.google_workspace_events_adapter import (
    MEET_WORKSPACE_EVENT_TYPES,
    GoogleWorkspaceEventsAdapter,
)


@pytest.mark.anyio
async def test_create_meet_space_subscription_uses_owner_topic_and_invitee_event_types() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"name": "operations/op-123", "done": True})

    async with httpx.AsyncClient(
        base_url="https://workspaceevents.googleapis.com/v1",
        transport=httpx.MockTransport(handler),
    ) as client:
        adapter = GoogleWorkspaceEventsAdapter(access_token="access-token", client=client)
        operation = await adapter.create_meet_space_subscription(
            target_resource="//meet.googleapis.com/spaces/space-123",
            pubsub_topic_name="projects/mi-dev/topics/owner-123",
        )

    assert operation["name"] == "operations/op-123"
    assert requests[0].url.path == "/v1/subscriptions"
    assert requests[0].headers["Authorization"] == "Bearer access-token"
    body = requests[0].read().decode()
    assert '"targetResource":"//meet.googleapis.com/spaces/space-123"' in body
    assert all(event_type in body for event_type in MEET_WORKSPACE_EVENT_TYPES)
    assert '"pubsubTopic":"projects/mi-dev/topics/owner-123"' in body
    assert '"ttl":"604800s"' in body


@pytest.mark.anyio
async def test_renew_meet_subscription_uses_ttl_update_mask() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"name": "operations/op-renew"})

    async with httpx.AsyncClient(
        base_url="https://workspaceevents.googleapis.com/v1",
        transport=httpx.MockTransport(handler),
    ) as client:
        adapter = GoogleWorkspaceEventsAdapter(access_token="access-token", client=client)
        await adapter.renew_subscription("subscriptions/sub-123")

    assert requests[0].method == "PATCH"
    assert requests[0].url.path == "/v1/subscriptions/sub-123"
    assert requests[0].url.params["updateMask"] == "ttl"
    assert requests[0].read() == b'{"ttl":"604800s"}'


@pytest.mark.anyio
async def test_delete_meet_subscription_uses_canonical_resource_name() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"name": "operations/op-delete"})

    async with httpx.AsyncClient(
        base_url="https://workspaceevents.googleapis.com/v1",
        transport=httpx.MockTransport(handler),
    ) as client:
        adapter = GoogleWorkspaceEventsAdapter(access_token="access-token", client=client)
        result = await adapter.delete_subscription("subscriptions/sub-123")

    assert result["name"] == "operations/op-delete"
    assert requests[0].method == "DELETE"
    assert requests[0].url.path == "/v1/subscriptions/sub-123"


@pytest.mark.anyio
async def test_create_meet_subscription_rejects_noncanonical_target_and_topic() -> None:
    async with httpx.AsyncClient(
        base_url="https://workspaceevents.googleapis.com/v1",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    ) as client:
        adapter = GoogleWorkspaceEventsAdapter(access_token="access-token", client=client)
        with pytest.raises(ValueError, match="canonical space"):
            await adapter.create_meet_space_subscription(
                target_resource="spaces/meeting-code",
                pubsub_topic_name="projects/mi-dev/topics/owner-123",
            )
        with pytest.raises(ValueError, match="full Google Cloud topic"):
            await adapter.create_meet_space_subscription(
                target_resource="//meet.googleapis.com/spaces/space-123",
                pubsub_topic_name="owner-123",
            )


@pytest.mark.anyio
async def test_create_meet_user_subscription_targets_all_owned_spaces() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"name": "operations/user-op-123", "done": True})

    async with httpx.AsyncClient(
        base_url="https://workspaceevents.googleapis.com/v1",
        transport=httpx.MockTransport(handler),
    ) as client:
        adapter = GoogleWorkspaceEventsAdapter(access_token="access-token", client=client)
        operation = await adapter.create_meet_user_subscription(
            target_resource="//cloudidentity.googleapis.com/users/123456789",
            pubsub_topic_name="projects/mi-dev/topics/owner-123",
        )

    assert operation["name"] == "operations/user-op-123"
    assert requests[0].url.path == "/v1/subscriptions"
    body = requests[0].read().decode()
    assert '"targetResource":"//cloudidentity.googleapis.com/users/123456789"' in body
    assert all(event_type in body for event_type in MEET_WORKSPACE_EVENT_TYPES)


@pytest.mark.anyio
async def test_create_meet_user_subscription_rejects_noncanonical_user_resource() -> None:
    async with httpx.AsyncClient(
        base_url="https://workspaceevents.googleapis.com/v1",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    ) as client:
        adapter = GoogleWorkspaceEventsAdapter(access_token="access-token", client=client)
        with pytest.raises(ValueError, match="canonical Cloud Identity user"):
            await adapter.create_meet_user_subscription(
                target_resource="//cloudidentity.googleapis.com/users/not-a-numeric-id",
                pubsub_topic_name="projects/mi-dev/topics/owner-123",
            )
