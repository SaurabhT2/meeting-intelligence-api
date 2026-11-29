from fastapi.testclient import TestClient

from app.api import library
from app.main import app

client = TestClient(app)
OWNER = "00000000-0000-0000-0000-000000000001"


class FakePreferencesRepository:
    def get_preferences(self, owner_id):
        assert owner_id == OWNER
        return {
            "owner_id": OWNER,
            "auto_generate_notes": False,
            "default_template_id": "00000000-0000-0000-0000-000000000001",
            "updated_at": "2026-11-29T00:00:00Z",
        }

    def update_preferences(self, owner_id, auto_generate_notes, default_template_id):
        assert owner_id == OWNER
        return {
            "owner_id": OWNER,
            "auto_generate_notes": auto_generate_notes,
            "default_template_id": (
                default_template_id or "00000000-0000-0000-0000-000000000001"
            ),
            "updated_at": "2026-11-29T00:00:00Z",
        }


def _auth(monkeypatch):
    from app.api import dependencies

    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    app.dependency_overrides[library.library_dependency] = lambda: FakePreferencesRepository()


def test_preferences_require_authentication():
    response = client.get("/api/v1/library/preferences")
    assert response.status_code == 401


def test_get_preferences_is_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.get(
            "/api/v1/library/preferences",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["owner_id"] == OWNER
        assert response.json()["auto_generate_notes"] is False
    finally:
        app.dependency_overrides.clear()


def test_update_preferences_persists_opt_in(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.patch(
            "/api/v1/library/preferences",
            json={"auto_generate_notes": True},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["auto_generate_notes"] is True
        assert response.json()["default_template_id"] == "00000000-0000-0000-0000-000000000001"
    finally:
        app.dependency_overrides.clear()
