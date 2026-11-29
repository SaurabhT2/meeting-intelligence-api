from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app.jobs.location_repository import LocationRepository
from app.schemas.locations import LocationPreferencesUpdate, LocationSnapshotCreate


def test_exact_location_requires_global_opt_in() -> None:
    with pytest.raises(ValidationError):
        LocationPreferencesUpdate(enabled=False, allow_exact=True)


def test_snapshot_requires_coordinate_pair() -> None:
    with pytest.raises(ValidationError):
        LocationSnapshotCreate(
            boundary="start",
            source="device_location",
            latitude=18.5,
        )


def test_manual_snapshot_requires_a_venue_or_coordinates() -> None:
    with pytest.raises(ValidationError):
        LocationSnapshotCreate(boundary="end", source="manual")


def test_approximate_snapshot_is_rounded_before_persistence() -> None:
    owner_id = str(uuid4())
    meeting_id = str(uuid4())
    idempotency_key = str(uuid4())
    now = datetime.now(UTC).isoformat()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/meeting_location_preferences"):
            return httpx.Response(
                200,
                json=[
                    {
                        "owner_id": owner_id,
                        "enabled": True,
                        "allow_exact": False,
                        "consent_version": "phase6-v1",
                        "updated_at": now,
                    }
                ],
            )
        if path.endswith("/meeting_location_consents"):
            return httpx.Response(
                200,
                json=[
                    {
                        "owner_id": owner_id,
                        "meeting_id": meeting_id,
                        "enabled": True,
                        "allow_exact": False,
                        "consent_version": "phase6-v1",
                        "consented_at": now,
                        "revoked_at": None,
                    }
                ],
            )
        if path.endswith("/meeting_location_snapshots") and request.method == "GET":
            return httpx.Response(200, json=[])
        if path.endswith("/meeting_location_snapshots") and request.method == "POST":
            body = __import__("json").loads(request.content)
            assert body["latitude"] == 18.123
            assert body["longitude"] == 73.124
            assert body["precision_level"] == "approximate"
            return httpx.Response(
                201,
                json=[
                    {
                        "id": str(uuid4()),
                        **body,
                        "created_at": now,
                    }
                ],
            )
        return httpx.Response(404, json={"message": "unexpected request"})

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LocationRepository("https://supabase.test", "service-role-test", client=client)
    result = repository.create_snapshot(
        owner_id,
        meeting_id,
        {
            "boundary": "start",
            "precision": "approximate",
            "latitude": 18.123456,
            "longitude": 73.123789,
            "venue_label": "Conference room",
            "captured_at": now,
            "source": "device_location",
            "idempotency_key": idempotency_key,
        },
    )
    assert result["precision"] == "approximate"
    assert result["latitude"] == 18.123
    assert result["longitude"] == 73.124
    assert any(request.method == "POST" for request in requests)
    client.close()


def test_exact_snapshot_is_rejected_without_both_exact_consents() -> None:
    owner_id = str(uuid4())
    meeting_id = str(uuid4())
    now = datetime.now(UTC).isoformat()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/meeting_location_preferences"):
            return httpx.Response(
                200,
                json=[
                    {
                        "owner_id": owner_id,
                        "enabled": True,
                        "allow_exact": False,
                        "consent_version": "phase6-v1",
                        "updated_at": now,
                    }
                ],
            )
        if request.url.path.endswith("/meeting_location_consents"):
            return httpx.Response(
                200,
                json=[
                    {
                        "owner_id": owner_id,
                        "meeting_id": meeting_id,
                        "enabled": True,
                        "allow_exact": True,
                        "consent_version": "phase6-v1",
                        "consented_at": now,
                        "revoked_at": None,
                    }
                ],
            )
        raise AssertionError("Exact consent should be rejected before snapshot persistence.")

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LocationRepository("https://supabase.test", "service-role-test", client=client)
    with pytest.raises(PermissionError):
        repository.create_snapshot(
            owner_id,
            meeting_id,
            {
                "boundary": "start",
                "precision": "exact",
                "latitude": 18.5,
                "longitude": 73.8,
                "venue_label": None,
                "captured_at": now,
                "source": "device_location",
                "idempotency_key": str(uuid4()),
            },
        )
    client.close()


def test_straight_line_distance_is_not_presented_as_route_distance() -> None:
    distance = LocationRepository._distance_meters(0, 0, 0, 1)
    assert 111_000 <= distance <= 112_000


def test_disabling_global_exact_revokes_meeting_exact_consent() -> None:
    owner_id = str(uuid4())
    now = datetime.now(UTC).isoformat()
    patched_meeting_consent = False
    preference_row = {
        "owner_id": owner_id,
        "enabled": True,
        "allow_exact": False,
        "consent_version": "phase6-v1",
        "updated_at": now,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal patched_meeting_consent
        if request.url.path.endswith("/meeting_location_preferences") and request.method == "POST":
            return httpx.Response(200, json=[preference_row])
        if request.url.path.endswith("/meeting_location_consents") and request.method == "PATCH":
            patched_meeting_consent = True
            assert __import__("json").loads(request.content)["allow_exact"] is False
            assert request.url.params.get("allow_exact") == "eq.true"
            return httpx.Response(204)
        if (
            request.url.path.endswith("/meeting_location_consent_events")
            and request.method == "POST"
        ):
            return httpx.Response(201, json=[])
        return httpx.Response(404, json={"message": "unexpected request"})

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LocationRepository("https://supabase.test", "service-role-test", client=client)
    result = repository.update_preferences(owner_id, enabled=True, allow_exact=False)
    assert result["allow_exact"] is False
    assert patched_meeting_consent
    client.close()


def test_location_meeting_picker_is_owner_scoped() -> None:
    owner_id = str(uuid4())
    meeting_id = str(uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path.endswith("/meetings")
        assert request.url.params.get("owner_id") == f"eq.{owner_id}"
        assert request.url.params.get("limit") == "100"
        return httpx.Response(
            200,
            json=[
                {
                    "id": meeting_id,
                    "title": "Customer review",
                    "started_at": datetime.now(UTC).isoformat(),
                    "ended_at": None,
                    "source": "android",
                }
            ],
        )

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LocationRepository("https://supabase.test", "service-role-test", client=client)
    rows = repository.list_meetings(owner_id)
    assert len(rows) == 1
    assert rows[0]["id"] == meeting_id
    client.close()


def test_search_and_timeline_preserve_precision_from_location_rpc() -> None:
    owner_id = str(uuid4())
    snapshot_id = str(uuid4())
    meeting_id = str(uuid4())
    captured_at = datetime.now(UTC).isoformat()
    rpc_row = {
        "id": snapshot_id,
        "meeting_id": meeting_id,
        "boundary": "start",
        "precision_level": "exact",
        "latitude": 18.5,
        "longitude": 73.8,
        "venue_label": "Conference room",
        "captured_at": captured_at,
        "source": "device_location",
        "consent_version": "phase6-v1",
        "meeting_title": "Planning",
        "meeting_started_at": captured_at,
        "meeting_ended_at": None,
        "entity_id": None,
        "entity_name": None,
        "association_type": None,
        "distance_meters": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/rpc/search_meeting_locations")
        assert __import__("json").loads(request.content)["p_owner_id"] == owner_id
        return httpx.Response(200, json=[rpc_row])

    client = httpx.Client(
        base_url="https://supabase.test/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = LocationRepository("https://supabase.test", "service-role-test", client=client)

    search_results = repository.search(owner_id)
    timeline = repository.travel_timeline(owner_id)

    assert search_results[0]["precision"] == "exact"
    assert "precision_level" not in search_results[0]
    assert timeline[0]["precision"] == "exact"
    assert "precision_level" not in timeline[0]
    client.close()
