from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import health
from app.main import app

client = TestClient(app)


def test_liveness() -> None:
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness() -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_worker_health_is_unknown_without_server_configuration(monkeypatch) -> None:
    monkeypatch.setattr(
        health,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url=None,
            supabase_service_role_key=None,
            worker_status_stale_after_seconds=45,
        ),
    )

    response = client.get("/health/worker")

    assert response.status_code == 200
    assert response.json() == {"status": "unknown", "last_seen_at": None}


def test_worker_health_returns_repository_status(monkeypatch) -> None:
    class FakeHeartbeatRepository:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_status(self, stale_after_seconds: int) -> dict[str, str | None]:
            assert stale_after_seconds == 45
            return {"status": "online", "last_seen_at": "2026-11-30T06:00:00+00:00"}

    monkeypatch.setattr(
        health,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="https://example.supabase.co",
            supabase_service_role_key="server-only-test-key",
            worker_status_stale_after_seconds=45,
        ),
    )
    monkeypatch.setattr(health, "WorkerHeartbeatRepository", FakeHeartbeatRepository)

    response = client.get("/health/worker")

    assert response.status_code == 200
    assert response.json()["status"] == "online"
    assert response.json()["last_seen_at"].startswith("2026-11-30T06:00:00")
