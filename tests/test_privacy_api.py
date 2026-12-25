from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import privacy
from app.main import app

client = TestClient(app)
OWNER = "00000000-0000-0000-0000-000000000001"


class FakePrivacyRepository:
    def __init__(self):
        self.rows = {}

    def get_retention_preferences(self, owner_id):
        assert owner_id == OWNER
        return self.rows.get(
            owner_id,
            {
                "audio_retention_days": 90,
                "transcript_retention_days": 90,
                "embedding_retention_days": 90,
                "updated_at": None,
            },
        )

    def update_retention_preferences(
        self, owner_id, audio_retention_days, transcript_retention_days, embedding_retention_days
    ):
        assert owner_id == OWNER
        self.rows[owner_id] = {
            "audio_retention_days": audio_retention_days,
            "transcript_retention_days": transcript_retention_days,
            "embedding_retention_days": embedding_retention_days,
            "updated_at": "2026-12-25T00:00:00Z",
        }
        return self.rows[owner_id]


def _auth(monkeypatch):
    from app.api import dependencies

    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    repository = FakePrivacyRepository()
    app.dependency_overrides[privacy.get_privacy_repository] = lambda: repository
    return repository


def test_retention_preferences_require_authentication():
    response = client.get("/api/v1/privacy/retention")
    assert response.status_code == 401


def test_retention_preferences_default_to_90_days_and_are_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    monkeypatch.setattr(
        privacy, "get_settings", lambda: SimpleNamespace(privacy_retention_enabled=False)
    )
    try:
        response = client.get(
            "/api/v1/privacy/retention",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["audio_retention_days"] == 90
        assert response.json()["transcript_retention_days"] == 90
        assert response.json()["embedding_retention_days"] == 90
        assert response.json()["enforcement_enabled"] is False
    finally:
        app.dependency_overrides.clear()


def test_retention_preferences_can_be_updated(monkeypatch):
    repository = _auth(monkeypatch)
    monkeypatch.setattr(
        privacy, "get_settings", lambda: SimpleNamespace(privacy_retention_enabled=False)
    )
    try:
        response = client.put(
            "/api/v1/privacy/retention",
            headers={"Authorization": "Bearer test-token"},
            json={
                "audio_retention_days": 60,
                "transcript_retention_days": 90,
                "embedding_retention_days": 30,
            },
        )
        assert response.status_code == 200
        assert response.json()["audio_retention_days"] == 60
        assert response.json()["transcript_retention_days"] == 90
        assert response.json()["embedding_retention_days"] == 30
        assert response.json()["enforcement_enabled"] is False
        assert repository.rows[OWNER]["embedding_retention_days"] == 30
    finally:
        app.dependency_overrides.clear()


def test_retention_preferences_reject_values_outside_supported_range(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.put(
            "/api/v1/privacy/retention",
            headers={"Authorization": "Bearer test-token"},
            json={
                "audio_retention_days": 0,
                "transcript_retention_days": 90,
                "embedding_retention_days": 30,
            },
        )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_retention_cron_is_secret_protected_and_disabled_by_default(monkeypatch):
    settings = SimpleNamespace(
        cron_secret="test-cron-secret",
        privacy_retention_enabled=False,
    )
    monkeypatch.setattr(privacy, "get_settings", lambda: settings)

    unauthorized = client.get("/api/v1/privacy/internal/cron/retention")
    assert unauthorized.status_code == 401

    response = client.get(
        "/api/v1/privacy/internal/cron/retention",
        headers={"Authorization": "Bearer test-cron-secret"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "disabled"
    assert response.json()["deleted"] == {
        "audio_objects_deleted": 0,
        "transcripts_deleted": 0,
        "embeddings_deleted": 0,
        "inference_payloads_deleted": 0,
    }


def test_retention_preferences_report_enabled_enforcement(monkeypatch):
    _auth(monkeypatch)
    monkeypatch.setattr(
        privacy,
        "get_settings",
        lambda: SimpleNamespace(
            privacy_retention_enabled=True,
            supabase_url="https://supabase.example",
            supabase_service_role_key="service-role",
            cron_secret="cron-secret",
        ),
    )
    try:
        response = client.get(
            "/api/v1/privacy/retention",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["enforcement_enabled"] is True
    finally:
        app.dependency_overrides.clear()



def test_retention_status_is_false_when_cron_secret_is_missing(monkeypatch):
    _auth(monkeypatch)
    monkeypatch.setattr(
        privacy,
        "get_settings",
        lambda: SimpleNamespace(
            privacy_retention_enabled=True,
            supabase_url="https://supabase.example",
            supabase_service_role_key="service-role",
            cron_secret=None,
        ),
    )
    try:
        response = client.get(
            "/api/v1/privacy/retention",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["enforcement_enabled"] is False
    finally:
        app.dependency_overrides.clear()
