import base64
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.meeting_capture import require_meeting_capture_repository
from app.main import app

client = TestClient(app)


class FakeEventRepository:
    def __init__(self) -> None:
        self.event = None

    def get_pubsub_quota_gate(self):
        return {"state": "NORMAL"}

    def accept_google_workspace_event(self, **kwargs):
        self.event = kwargs
        return {"owner_id": "owner-1", "delivery_id": "delivery-1", "duplicate": False}

    def claim_google_workspace_event_delivery(self, delivery_id):
        assert delivery_id == "delivery-1"
        return {
            "claimed": True,
            "delivery_status": "processing",
            "owner_id": "owner-1",
            "connection_id": "connection-1",
            "external_account_id": "google-account-1",
            "provider_resource_name": "//meet.googleapis.com/spaces/space-1",
            "event_type": self.event["event_type"],
            "event_subject": self.event["subject"],
            "event_data": self.event["event_data"],
        }

    def complete_google_workspace_event_delivery(self, delivery_id, *, success, error_code=None):
        assert delivery_id == "delivery-1"
        assert success is True
        return True

    def get_credentials(self, owner_id, connection_id):
        return {
            "provider": "google_meet",
            "external_account_id": "google-account-1",
            "granted_scopes": ["https://www.googleapis.com/auth/meetings.space.readonly"],
            "metadata": {},
            "credentials": {
                "access_token": "access-token-value",
                "refresh_token": "refresh-token-value",
                "expires_at": 4102444800,
            },
        }

    def upsert_external_meeting_link(self, owner_id, payload):
        return {"id": "link-1", "meeting_id": None}

    def upsert_artifact(self, owner_id, payload):
        return {"id": "artifact-1", "status": "discovered"}

    def ingest_transcript(self, owner_id, artifact_id, transcript):
        assert transcript == "Speaker A: Captured transcript."
        return {"meeting_id": "meeting-1", "transcript_id": "transcript-1", "replayed": False}



def _settings(enabled: bool = True):
    return SimpleNamespace(
        google_workspace_events_enabled=enabled,
        google_workspace_events_project_id="mi-dev",
        google_workspace_events_push_audience=(
            "https://api.example.test/api/v1/meeting-capture/google-workspace/events/pubsub"
        ),
        google_workspace_events_push_service_account_email=(
            "pubsub-push@mi-dev.iam.gserviceaccount.com"
        ),
        google_meet_oauth_client_id="meet-client",
        google_meet_oauth_client_secret="meet-secret",
        supabase_url="https://supabase.example.test",
        supabase_service_role_key="service-role-test",
    )



def _payload():
    event = {
        "id": "event-1",
        "type": "google.workspace.meet.conference.v2.started",
        "subject": "//meet.googleapis.com/spaces/space-1",
        "data": {"conferenceRecord": {"name": "conferenceRecords/conf-1"}},
    }
    return {
        "subscription": "projects/mi-dev/subscriptions/meet-events",
        "message": {
            "messageId": "pubsub-1",
            "data": base64.b64encode(json.dumps(event).encode()).decode(),
        },
    }


def test_google_workspace_event_ingress_is_disabled_by_default(monkeypatch) -> None:
    import app.api.meeting_capture as capture_api

    monkeypatch.setattr(capture_api, "get_settings", lambda: _settings(False))
    app.dependency_overrides[require_meeting_capture_repository] = lambda: FakeEventRepository()
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-workspace/events/pubsub",
            json=_payload(),
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "GOOGLE_WORKSPACE_EVENTS_INGRESS_DISABLED"


def test_google_workspace_event_ingress_authenticates_and_persists_owner_bound_event(
    monkeypatch,
) -> None:
    import app.api.meeting_capture as capture_api

    repository = FakeEventRepository()
    monkeypatch.setattr(capture_api, "get_settings", _settings)
    monkeypatch.setattr(
        capture_api,
        "verify_google_pubsub_push_token",
        lambda *args, **kwargs: {"email": "pubsub-push@mi-dev.iam.gserviceaccount.com"},
    )
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-workspace/events/pubsub",
            headers={"Authorization": "Bearer verified-token"},
            json=_payload(),
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 202
    assert response.json() == {
        "accepted": True,
        "duplicate": False,
        "processed": True,
    }
    assert repository.event["subscription_name"] == "projects/mi-dev/subscriptions/meet-events"
    assert repository.event["event_id"] == "event-1"
    assert repository.event["event_type"] == "google.workspace.meet.conference.v2.started"
    assert repository.event["event_data"]["conferenceRecord"]["name"] == "conferenceRecords/conf-1"


def test_transcript_file_event_ingests_and_queues_existing_mi_index(monkeypatch) -> None:
    import app.api.meeting_capture as capture_api

    repository = FakeEventRepository()
    event = {
        "id": "event-transcript-1",
        "type": "google.workspace.meet.transcript.v2.fileGenerated",
        "subject": "//meet.googleapis.com/spaces/space-1",
        "data": {"transcript": {"name": "conferenceRecords/conf-1/transcripts/transcript-1"}},
    }
    payload = {
        "subscription": "projects/mi-dev/subscriptions/meet-events",
        "message": {
            "messageId": "pubsub-transcript-1",
            "data": base64.b64encode(json.dumps(event).encode()).decode(),
        },
    }

    class FakeAdapter:
        def __init__(self, **kwargs):
            pass

        async def fetch_transcript_entries(self, **kwargs):
            return [
                {
                    "text": "Captured transcript.",
                    "start_time": None,
                    "participant": {"displayName": "Speaker A"},
                }
            ]

    class FakeIndexRepository:
        queued = None

        def __init__(self, *args):
            pass

        def enqueue_index(self, owner_id, meeting_ids):
            self.queued = (owner_id, meeting_ids)

    monkeypatch.setattr(capture_api, "get_settings", _settings)
    monkeypatch.setattr(
        capture_api,
        "verify_google_pubsub_push_token",
        lambda *args, **kwargs: {"email": "pubsub-push@mi-dev.iam.gserviceaccount.com"},
    )
    monkeypatch.setattr(
        capture_api,
        "ensure_fresh_access_token",
        lambda client, credentials, *args: credentials,
    )
    monkeypatch.setattr(capture_api, "GoogleMeetAdapter", FakeAdapter)
    monkeypatch.setattr(capture_api, "MeetingAssistantJobRepository", FakeIndexRepository)
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-workspace/events/pubsub",
            headers={"Authorization": "Bearer verified-token"},
            json=payload,
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 202
    assert response.json()["processed"] is True
    assert repository.event["event_id"] == "event-transcript-1"


def test_google_workspace_event_ingress_acknowledges_and_drops_when_quota_closed(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeEventRepository()
    repository.get_pubsub_quota_gate = lambda: {
        "state": "UNKNOWN",
        "trip_reason": "billing_account_meter_not_configured",
    }
    monkeypatch.setattr(capture_api, "get_settings", _settings)
    monkeypatch.setattr(
        capture_api,
        "verify_google_pubsub_push_token",
        lambda *args, **kwargs: {"email": "pubsub-push@mi-dev.iam.gserviceaccount.com"},
    )
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-workspace/events/pubsub",
            headers={"Authorization": "Bearer verified-token"},
            json=_payload(),
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 202
    assert response.json() == {
        "accepted": False,
        "paused": True,
        "reason": "pubsub_quota_circuit_closed",
    }
    assert repository.event is None
