from fastapi.testclient import TestClient

from app.api import notes_templates
from app.main import app

client = TestClient(app)
OWNER = "00000000-0000-0000-0000-000000000001"
TEMPLATE = "00000000-0000-0000-0000-000000000010"


class FakeTemplateRepository:
    def list_templates(self, owner_id):
        assert owner_id == OWNER
        return [self.create_template_row(owner_id, "Custom", False)]

    @staticmethod
    def create_template_row(owner_id, name, is_builtin):
        return {
            "id": TEMPLATE,
            "owner_id": owner_id if not is_builtin else None,
            "name": name,
            "description": "Structured review",
            "prompt": "Focus on decisions and risks.",
            "sections": [{"key": "decisions", "heading": "Decisions"}],
            "is_builtin": is_builtin,
            "created_at": "2026-11-29T00:00:00Z",
        }

    def create_template(self, owner_id, name, description, prompt, sections):
        return {
            **self.create_template_row(owner_id, name, False),
            "description": description,
            "prompt": prompt,
            "sections": sections,
        }

    def update_template(self, owner_id, template_id, name, description, prompt, sections):
        assert owner_id == OWNER
        assert template_id == TEMPLATE
        if name == "Missing":
            return None
        return {
            **self.create_template_row(owner_id, name, False),
            "description": description,
            "prompt": prompt,
            "sections": sections,
        }

    def delete_template(self, owner_id, template_id):
        return False


def _auth(monkeypatch):
    from app.api import dependencies

    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    template_repository = notes_templates.get_notes_template_repository
    app.dependency_overrides[template_repository] = FakeTemplateRepository


def test_list_notes_templates_requires_authentication():
    response = client.get("/api/v1/notes/templates")
    assert response.status_code == 401


def test_create_notes_template_is_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.post(
            "/api/v1/notes/templates",
            json={
                "name": "Weekly review",
                "description": "Review the week",
                "prompt": "Summarize outcomes, risks and actions.",
                "sections": [
                    {"key": "outcomes", "heading": "Outcomes"},
                    {"key": "risks", "heading": "Risks"},
                ],
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 201
        assert response.json()["owner_id"] == OWNER
        assert response.json()["is_builtin"] is False
        assert len(response.json()["sections"]) == 2
    finally:
        app.dependency_overrides.clear()


def test_list_notes_templates_returns_available_templates(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.get(
            "/api/v1/notes/templates",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()[0]["name"] == "Custom"
    finally:
        app.dependency_overrides.clear()


def test_update_notes_template_is_owner_scoped_and_returns_updated_template(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.put(
            f"/api/v1/notes/templates/{TEMPLATE}",
            json={
                "name": "Leadership review",
                "description": "Updated review",
                "prompt": "Focus on decisions, owners and risks.",
                "sections": [{"key": "decisions", "heading": "Decisions"}],
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["owner_id"] == OWNER
        assert response.json()["name"] == "Leadership review"
        assert response.json()["description"] == "Updated review"
        assert response.json()["prompt"] == "Focus on decisions, owners and risks."
    finally:
        app.dependency_overrides.clear()


def test_update_notes_template_returns_404_for_missing_or_non_owned_template(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.put(
            f"/api/v1/notes/templates/{TEMPLATE}",
            json={
                "name": "Missing",
                "description": "",
                "prompt": "A valid prompt.",
                "sections": [{"key": "summary", "heading": "Summary"}],
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "NOTES_TEMPLATE_NOT_FOUND"
    finally:
        app.dependency_overrides.clear()


def test_update_notes_template_validates_payload(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.put(
            f"/api/v1/notes/templates/{TEMPLATE}",
            json={
                "name": "Updated",
                "description": "",
                "prompt": "",
                "sections": [{"key": "summary", "heading": "Summary"}],
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_delete_template_cannot_delete_missing_or_builtin_template(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.delete(
            f"/api/v1/notes/templates/{TEMPLATE}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()
