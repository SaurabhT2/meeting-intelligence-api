from fastapi.testclient import TestClient

from app.api import account
from app.main import app

client = TestClient(app)
OWNER = "00000000-0000-0000-0000-000000000001"


class FakeRepository:
    def __init__(self):
        self.vault_deleted = False
        self.user_deleted = False

    def export_owner_data(self, owner_id):
        assert owner_id == OWNER
        return {"owner_id": owner_id, "tables": {"meetings": [{"id": "m1"}]}}

    def list_live_chunk_paths(self, owner_id):
        assert owner_id == OWNER
        return ["live/owner-session/chunk.wav"]

    def prepare_owner_account_deletion(self, owner_id):
        assert owner_id == OWNER
        return 0

    def delete_owner_vault_secrets(self, owner_id):
        assert owner_id == OWNER
        self.vault_deleted = True
        return 2

    def delete_auth_user(self, owner_id):
        assert owner_id == OWNER
        self.user_deleted = True

    def close(self):
        pass


class FakeStorage:
    instances = []

    def __init__(self, *args):
        self.deleted = []
        self.bucket = args[-1]
        self.instances.append(self)

    def list_objects(self, prefix, limit=1000, cursor=None, with_delimiter=False):
        if self.bucket == "meeting-audio":
            return {"objects": [{"name": "meeting-audio-file.m4a"}], "hasNext": False}
        return {"objects": [{"name": "meeting-photo.jpg"}], "hasNext": False}

    def object_exists(self, path):
        return True

    def create_signed_download_url(self, path, expires_in_seconds=3600):
        return {
            "signed_url": f"https://storage.invalid/{self.bucket}/{path}",
            "expires_in_seconds": expires_in_seconds,
        }

    def delete(self, path):
        self.deleted.append(path)

    def close(self):
        pass


def _authenticated(monkeypatch):
    from app.api import dependencies

    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    repository = FakeRepository()
    monkeypatch.setattr(account, "_privacy_repository", lambda: repository)
    monkeypatch.setattr(account, "SupabaseStorage", FakeStorage)
    return repository


def test_account_export_requires_authentication():
    response = client.get("/api/v1/account/export")
    assert response.status_code == 401


def test_account_export_includes_owner_data_and_signed_storage_files(monkeypatch):
    _authenticated(monkeypatch)
    try:
        response = client.get(
            "/api/v1/account/export",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.headers["content-disposition"].startswith("attachment;")
        payload = response.json()
        assert payload["owner_id"] == OWNER
        assert payload["tables"]["meetings"] == [{"id": "m1"}]
        assert len(payload["files"]) == 3
        assert all(
            file["download_url"].startswith("https://storage.invalid/") for file in payload["files"]
        )
    finally:
        app.dependency_overrides.clear()


def test_account_delete_requires_exact_confirmation(monkeypatch):
    _authenticated(monkeypatch)
    try:
        response = client.request(
            "DELETE",
            "/api/v1/account/me",
            headers={"Authorization": "Bearer test-token"},
            json={"confirmation": "delete"},
        )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_account_delete_removes_storage_vault_and_auth_user(monkeypatch):
    repository = _authenticated(monkeypatch)
    FakeStorage.instances = []
    try:
        response = client.request(
            "DELETE",
            "/api/v1/account/me",
            headers={"Authorization": "Bearer test-token"},
            json={"confirmation": "DELETE MY ACCOUNT"},
        )
        assert response.status_code == 200
        assert response.json() == {"status": "deleted"}
        assert repository.vault_deleted
        assert repository.user_deleted
        assert len(FakeStorage.instances) == 2
        assert all(storage.deleted for storage in FakeStorage.instances)
    finally:
        app.dependency_overrides.clear()
