import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.jobs.worker_heartbeat_repository import WorkerHeartbeatRepository


def make_repository(handler):
    client = httpx.Client(
        base_url="https://whisper.example.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return WorkerHeartbeatRepository(
        "https://whisper.example.supabase.co",
        "service-role-test-key",
        client=client,
    )


def test_set_status_upserts_server_only_worker_record() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/rest/v1/worker_heartbeats"
        assert request.url.params["on_conflict"] == "worker_id"
        assert request.headers["apikey"] == "service-role-test-key"
        assert request.headers["Authorization"] == "Bearer service-role-test-key"
        assert request.headers["Prefer"] == "resolution=merge-duplicates,return=minimal"
        payload = json.loads(request.content)
        assert payload["worker_id"] == "worker-test"
        assert payload["worker_type"] == "local_gpu"
        assert payload["status"] == "online"
        assert payload["last_seen_at"]
        return httpx.Response(204)

    make_repository(handler).set_status("worker-test", "online")


def test_set_status_rejects_invalid_values() -> None:
    repository = make_repository(lambda _request: httpx.Response(204))

    with pytest.raises(ValueError):
        repository.set_status("", "online")
    with pytest.raises(ValueError):
        repository.set_status("worker-test", "busy")


def test_get_status_returns_unknown_when_no_worker_has_reported() -> None:
    repository = make_repository(lambda _request: httpx.Response(200, json=[]))

    assert repository.get_status(45) == {"status": "unknown", "last_seen_at": None}


def test_get_status_marks_fresh_heartbeat_online() -> None:
    last_seen = datetime.now(UTC).isoformat()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"status": "online", "last_seen_at": last_seen}],
        )

    result = make_repository(handler).get_status(45)

    assert result["status"] == "online"
    assert result["last_seen_at"] == last_seen


def test_get_status_marks_stale_heartbeat_offline() -> None:
    last_seen = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"status": "online", "last_seen_at": last_seen}],
        )

    result = make_repository(handler).get_status(45)

    assert result["status"] == "offline"
    assert result["last_seen_at"] == last_seen


def test_get_status_keeps_worker_online_when_another_instance_shuts_down() -> None:
    fresh_online = datetime.now(UTC).isoformat()
    newer_offline = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["order"] == "last_seen_at.desc"
        assert "limit" not in request.url.params
        return httpx.Response(
            200,
            json=[
                {"status": "offline", "last_seen_at": newer_offline},
                {"status": "online", "last_seen_at": fresh_online},
            ],
        )

    result = make_repository(handler).get_status(45)

    assert result == {"status": "online", "last_seen_at": fresh_online}


def test_get_status_is_offline_when_no_instance_is_fresh_and_online() -> None:
    older_online = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    latest_offline = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"status": "offline", "last_seen_at": latest_offline},
                {"status": "online", "last_seen_at": older_online},
            ],
        )

    result = make_repository(handler).get_status(45)

    assert result == {"status": "offline", "last_seen_at": latest_offline}


def test_get_status_rejects_non_positive_stale_threshold() -> None:
    repository = make_repository(lambda _request: httpx.Response(200, json=[]))

    with pytest.raises(ValueError):
        repository.get_status(0)
