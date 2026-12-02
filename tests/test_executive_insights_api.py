"""Phase 4 insight endpoints: authentication, owner derivation and error contracts."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api import dependencies
from app.api.commitments import get_commitment_repository
from app.api.executive_insights import get_executive_insights_repository
from app.api.executive_memory import get_executive_memory_repository
from app.jobs.executive_insights_repository import (
    EscalationStateConflict,
    InvalidPriorityTransition,
    PriorityStatusConflict,
)
from app.main import app

OWNER = "00000000-0000-0000-0000-000000000001"
OTHER_ID = "00000000-0000-0000-0000-0000000000aa"
HEADERS = {"Authorization": "Bearer synthetic-test-token"}
NOW = datetime.now(UTC)

UNAUTHENTICATED = [
    ("get", "/api/v1/memory/decision-dashboard"),
    ("get", "/api/v1/memory/decision-conflicts"),
    ("post", "/api/v1/memory/decision-conflicts/scan"),
    ("patch", f"/api/v1/memory/decision-conflicts/{OTHER_ID}"),
    ("get", "/api/v1/memory/priorities"),
    ("post", "/api/v1/memory/priorities"),
    ("get", f"/api/v1/memory/priorities/{OTHER_ID}"),
    ("post", f"/api/v1/memory/priorities/{OTHER_ID}/transition"),
    ("get", f"/api/v1/memory/priorities/{OTHER_ID}/events"),
    ("delete", f"/api/v1/memory/priorities/{OTHER_ID}"),
    ("get", "/api/v1/memory/promise-delivery"),
    ("get", "/api/v1/memory/risks"),
    ("get", "/api/v1/memory/risk-reviews"),
    ("post", "/api/v1/memory/risk-reviews"),
    ("get", "/api/v1/memory/escalations"),
    ("post", "/api/v1/memory/escalations/generate"),
    ("patch", f"/api/v1/memory/escalations/{OTHER_ID}"),
]


@pytest.mark.parametrize(("method", "path"), UNAUTHENTICATED)
def test_every_insight_endpoint_requires_authentication(method, path) -> None:
    response = TestClient(app).request(method, path, json={})
    assert response.status_code == 401


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated", "email": "owner@example.test"},
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


class MemoryDouble:
    def __init__(self, decisions=None):
        self.decisions = decisions or []
        self.calls = []

    def list_decisions(self, owner_id, status, limit):
        self.calls.append(("decisions", owner_id, status, limit))
        return self.decisions


class CommitmentDouble:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.calls = []

    def list_commitments(self, owner_id, **kwargs):
        self.calls.append((owner_id, kwargs))
        return self.rows


def row(**overrides):
    base = {
        "id": "00000000-0000-0000-0000-0000000000b1",
        "owner_id": OWNER,
        "created_at": NOW.isoformat(),
        "updated_at": NOW.isoformat(),
    }
    row_ = {**base, **overrides}
    if overrides.pop("_no_updated_at", False):
        row_.pop("updated_at", None)
        row_.pop("_no_updated_at", None)
    return row_


class InsightsDouble:
    def __init__(self):
        self.calls = []
        self.conflicts = []
        self.priorities = []
        self.escalations = []
        self.risk_reviews = []
        self.raise_on_transition = None
        self.raise_on_escalation = None
        self.existing_priority = True
        self.stored = []

    def list_decision_conflicts(self, owner_id, review_state, limit):
        self.calls.append(("conflicts", owner_id, review_state, limit))
        return self.conflicts

    def scan_decision_conflicts(self, owner_id):
        self.calls.append(("scan", owner_id))
        return 2

    def review_decision_conflict(self, owner_id, conflict_id, review_state):
        self.calls.append(("review", owner_id, conflict_id, review_state))
        if conflict_id.endswith("aa"):
            return None
        return row(
            id=conflict_id,
            decision_a_id=OTHER_ID,
            decision_b_id="00000000-0000-0000-0000-0000000000bb",
            conflict_type="antonym",
            similarity=1.0,
            reasons=["Opposing actions."],
            review_state=review_state,
            detected_by="rules-v1",
        )

    def create_priority(self, owner_id, payload):
        self.calls.append(("create_priority", owner_id, payload))
        return row(title=payload["title"], status="proposed", status_changed_at=NOW.isoformat())

    def list_priorities(self, owner_id, status, limit):
        self.calls.append(("priorities", owner_id, status, limit))
        return self.priorities

    def get_priority(self, owner_id, priority_id):
        return (
            row(title="p", status="active", status_changed_at=NOW.isoformat())
            if (self.existing_priority)
            else None
        )

    def transition_priority(self, owner_id, priority_id, expected, target, note):
        self.calls.append(("transition", owner_id, priority_id, expected, target, note))
        if self.raise_on_transition:
            raise self.raise_on_transition
        return row(title="p", status=target, status_changed_at=NOW.isoformat())

    def list_priority_events(self, owner_id, priority_id):
        return [
            row(
                priority_id=priority_id,
                from_status=None,
                to_status="proposed",
                note="created",
                _no_updated_at=True,
            )
        ]

    def delete_priority(self, owner_id, priority_id):
        self.calls.append(("delete_priority", owner_id, priority_id))
        return self.existing_priority

    def list_risk_observations(self, owner_id, limit):
        return []

    def list_risk_reviews(self, owner_id, limit):
        self.calls.append(("risk_reviews", owner_id, limit))
        return self.risk_reviews

    def upsert_risk_review(self, owner_id, source_key, risk_type, state, note):
        self.calls.append(("upsert_risk_review", owner_id, source_key, risk_type, state, note))
        record = row(
            owner_id=owner_id,
            id="00000000-0000-0000-0000-0000000000d1",
            source_key=source_key,
            risk_type=risk_type,
            state=state,
            note=note,
            updated_at=NOW.isoformat(),
        )
        self.risk_reviews = [item for item in self.risk_reviews if item["source_key"] != source_key]
        self.risk_reviews.insert(0, record)
        return record

    def list_escalations(self, owner_id, state, limit):
        self.calls.append(("escalations", owner_id, state, limit))
        return self.escalations

    def store_escalations(self, owner_id, suggestions):
        self.calls.append(("store_escalations", owner_id))
        self.stored = suggestions
        return suggestions[:1]

    def update_escalation_state(self, owner_id, escalation_id, state, note):
        self.calls.append(("escalation_state", owner_id, escalation_id, state, note))
        if self.raise_on_escalation:
            raise self.raise_on_escalation
        if escalation_id.endswith("aa"):
            return None
        return row(
            id=escalation_id,
            source_key="k",
            trigger_type="overdue_commitment",
            severity="high",
            subject_type="commitment",
            subject_id=OTHER_ID,
            title="t",
            rationale="r",
            evidence={},
            state=state,
            state_changed_at=NOW.isoformat(),
            _no_updated_at=True,
        )


@pytest.fixture
def doubles():
    memory, commitments, insights = MemoryDouble(), CommitmentDouble(), InsightsDouble()
    app.dependency_overrides[get_executive_memory_repository] = lambda: memory
    app.dependency_overrides[get_commitment_repository] = lambda: commitments
    app.dependency_overrides[get_executive_insights_repository] = lambda: insights
    return memory, commitments, insights


def test_insight_endpoints_report_unavailable_store_without_repository(client) -> None:
    app.dependency_overrides[get_executive_memory_repository] = lambda: None
    app.dependency_overrides[get_executive_insights_repository] = lambda: None
    response = client.get("/api/v1/memory/priorities", headers=HEADERS)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "EXECUTIVE_MEMORY_STORE_REQUIRED"


def test_dashboard_uses_verified_owner_and_open_conflicts(client, doubles) -> None:
    memory, _, insights = doubles
    memory.decisions = [
        {
            "id": "d1",
            "title": "Pending",
            "decision_text": "Pending",
            "status": "proposed",
            "created_at": (NOW - timedelta(days=20)).isoformat(),
            "updated_at": NOW.isoformat(),
        }
    ]
    response = client.get("/api/v1/memory/decision-dashboard?stale_after_days=7", headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["pending"] == 1
    assert body["summary"]["stale"] == 1
    assert body["pending_decisions"][0]["stale"] is True
    assert ("decisions", OWNER, None, 200) in memory.calls
    assert ("conflicts", OWNER, "open", 200) in insights.calls


def test_dashboard_rejects_out_of_range_stale_window(client, doubles) -> None:
    assert (
        client.get("/api/v1/memory/decision-dashboard?stale_after_days=0", headers=HEADERS)
    ).status_code == 422


def test_conflict_review_and_scan(client, doubles) -> None:
    _, _, insights = doubles
    scan = client.post("/api/v1/memory/decision-conflicts/scan", headers=HEADERS)
    assert scan.json() == {"new_candidates": 2}
    ok = client.patch(
        f"/api/v1/memory/decision-conflicts/{OTHER_ID[:-2]}b1",
        headers=HEADERS,
        json={"review_state": "dismissed"},
    )
    assert ok.status_code == 200
    assert ok.json()["review_state"] == "dismissed"
    missing = client.patch(
        f"/api/v1/memory/decision-conflicts/{OTHER_ID}",
        headers=HEADERS,
        json={"review_state": "confirmed"},
    )
    assert missing.status_code == 404
    invalid = client.patch(
        f"/api/v1/memory/decision-conflicts/{OTHER_ID}",
        headers=HEADERS,
        json={"review_state": "open"},
    )
    assert invalid.status_code == 422
    assert all(call[1] == OWNER for call in insights.calls)


def test_priority_create_validates_and_derives_owner(client, doubles) -> None:
    _, _, insights = doubles
    blank = client.post("/api/v1/memory/priorities", headers=HEADERS, json={"title": "   "})
    assert blank.status_code == 422
    created = client.post(
        "/api/v1/memory/priorities",
        headers=HEADERS,
        json={"title": "  Ship v2  ", "target_date": "2027-01-31"},
    )
    assert created.status_code == 201
    call = next(c for c in insights.calls if c[0] == "create_priority")
    assert call[1] == OWNER
    assert call[2]["title"] == "Ship v2"
    assert "owner_id" not in call[2]
    # A client can never choose the owner: unknown fields are rejected outright.
    spoofed = client.post(
        "/api/v1/memory/priorities",
        headers=HEADERS,
        json={"title": "Ship v2", "owner_id": OTHER_ID},
    )
    assert spoofed.status_code == 422


def test_priority_transition_contract(client, doubles) -> None:
    _, _, insights = doubles
    url = f"/api/v1/memory/priorities/{OTHER_ID}/transition"
    ok = client.post(
        url,
        headers=HEADERS,
        json={"expected_status": "active", "to_status": "at_risk", "note": "slipping"},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "at_risk"
    assert ("transition", OWNER, OTHER_ID, "active", "at_risk", "slipping") in insights.calls

    # Illegal lifecycle moves are rejected before touching the database.
    before = len(insights.calls)
    terminal = client.post(
        url, headers=HEADERS, json={"expected_status": "achieved", "to_status": "active"}
    )
    assert terminal.status_code == 422
    assert terminal.json()["detail"]["code"] == "MEMORY_PRIORITY_INVALID_TRANSITION"
    noop = client.post(
        url, headers=HEADERS, json={"expected_status": "active", "to_status": "active"}
    )
    assert noop.status_code == 422
    assert len(insights.calls) == before


@pytest.mark.parametrize(
    ("raised", "status_code", "code"),
    [
        (PriorityStatusConflict(), 409, "MEMORY_PRIORITY_STATUS_CONFLICT"),
        (InvalidPriorityTransition(), 422, "MEMORY_PRIORITY_INVALID_TRANSITION"),
    ],
)
def test_priority_transition_maps_repository_errors(client, doubles, raised, status_code, code):
    _, _, insights = doubles
    insights.raise_on_transition = raised
    response = client.post(
        f"/api/v1/memory/priorities/{OTHER_ID}/transition",
        headers=HEADERS,
        json={"expected_status": "active", "to_status": "paused"},
    )
    assert response.status_code == status_code
    assert response.json()["detail"]["code"] == code


def test_priority_missing_returns_404(client, doubles) -> None:
    _, _, insights = doubles
    insights.existing_priority = False
    assert client.get(f"/api/v1/memory/priorities/{OTHER_ID}", headers=HEADERS).status_code == 404
    assert (
        client.get(f"/api/v1/memory/priorities/{OTHER_ID}/events", headers=HEADERS).status_code
        == 404
    )
    assert (
        client.delete(f"/api/v1/memory/priorities/{OTHER_ID}", headers=HEADERS).status_code == 404
    )


def test_priority_events_and_delete(client, doubles) -> None:
    events = client.get(f"/api/v1/memory/priorities/{OTHER_ID}/events", headers=HEADERS)
    assert events.status_code == 200
    assert events.json()[0]["to_status"] == "proposed"
    assert (
        client.delete(f"/api/v1/memory/priorities/{OTHER_ID}", headers=HEADERS).status_code == 204
    )


def test_promise_delivery_reads_commitment_history_for_verified_owner(client, doubles) -> None:
    _, commitments, _ = doubles
    commitments.rows = [
        {
            "id": "c1",
            "meeting_id": "m1",
            "text": "Send the deck",
            "assignee": "Asha",
            "due_date": (NOW - timedelta(days=3)).date().isoformat(),
            "status": "open",
            "review_state": "confirmed",
            "carried_from": None,
            "carried_to": None,
            "completed_at": None,
            "created_at": (NOW - timedelta(days=10)).isoformat(),
            "updated_at": NOW.isoformat(),
        }
    ]
    response = client.get("/api/v1/memory/promise-delivery?window_days=30", headers=HEADERS)
    assert response.status_code == 200
    assert response.json()["overall"]["open_overdue"] == 1
    owner, kwargs = commitments.calls[0]
    assert owner == OWNER
    assert kwargs["include_history"] is True
    assert (
        client.get("/api/v1/memory/promise-delivery?window_days=1", headers=HEADERS).status_code
        == 422
    )


def test_risks_endpoint_filters_by_minimum_severity(client, doubles) -> None:
    _, commitments, _ = doubles
    commitments.rows = [
        {
            "id": "c-low",
            "meeting_id": "m1",
            "text": "a",
            "status": "open",
            "review_state": "confirmed",
            "due_date": (NOW - timedelta(days=1)).date().isoformat(),
        },
        {
            "id": "c-high",
            "meeting_id": "m2",
            "text": "b",
            "status": "open",
            "review_state": "confirmed",
            "due_date": (NOW - timedelta(days=30)).date().isoformat(),
        },
    ]
    everything = client.get("/api/v1/memory/risks", headers=HEADERS).json()
    assert everything["summary"]["total"] == 2
    high_only = client.get("/api/v1/memory/risks?min_severity=high", headers=HEADERS).json()
    assert [r["subject_id"] for r in high_only["risks"]] == ["c-high"]
    assert client.get("/api/v1/memory/risks?min_severity=bogus", headers=HEADERS).status_code == 422


def test_generate_escalations_is_suggestion_only_and_reports_dedupe(client, doubles) -> None:
    _, commitments, insights = doubles
    commitments.rows = [
        {
            "id": "c-high",
            "meeting_id": "m2",
            "text": "b",
            "assignee": "Asha",
            "status": "open",
            "review_state": "confirmed",
            "due_date": (NOW - timedelta(days=30)).date().isoformat(),
        }
    ]
    response = client.post("/api/v1/memory/escalations/generate", headers=HEADERS)
    assert response.status_code == 200
    assert response.json() == {"considered": 1, "created": 1, "already_tracked": 0}
    assert insights.stored[0]["source_key"] == "overdue_commitment:c-high"
    assert insights.stored[0]["suggested_recipient"] == "Asha"
    assert ("store_escalations", OWNER) in insights.calls


def test_escalation_state_workflow_errors(client, doubles) -> None:
    _, _, insights = doubles
    ok = client.patch(
        f"/api/v1/memory/escalations/{OTHER_ID[:-2]}b1",
        headers=HEADERS,
        json={"state": "accepted", "note": "Will raise at Monday review"},
    )
    assert ok.status_code == 200
    assert ok.json()["state"] == "accepted"
    assert (
        client.patch(
            f"/api/v1/memory/escalations/{OTHER_ID}", headers=HEADERS, json={"state": "resolved"}
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/memory/escalations/{OTHER_ID}", headers=HEADERS, json={"state": "suggested"}
        ).status_code
        == 422
    )
    insights.raise_on_escalation = EscalationStateConflict()
    conflict = client.patch(
        f"/api/v1/memory/escalations/{OTHER_ID[:-2]}b1",
        headers=HEADERS,
        json={"state": "resolved"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "MEMORY_ESCALATION_STATE_CONFLICT"


def test_risk_review_list_is_owner_scoped_and_bounded(client, doubles) -> None:
    _, _, insights = doubles
    insights.risk_reviews = [
        row(
            id="00000000-0000-0000-0000-0000000000d1",
            source_key="overdue_commitment:commitment:c1",
            risk_type="overdue_commitment",
            state="dismissed",
            note=None,
        )
    ]
    response = client.get("/api/v1/memory/risk-reviews?limit=25", headers=HEADERS)
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert ("risk_reviews", OWNER, 25) in insights.calls


def test_risk_review_upsert_is_owner_scoped_and_source_only(client, doubles) -> None:
    _, _, insights = doubles
    payload = {
        "source_key": "overdue_commitment:commitment:c1",
        "risk_type": "overdue_commitment",
        "state": "dismissed",
        "note": "Reviewed; source remains unchanged.",
    }
    response = client.post("/api/v1/memory/risk-reviews", json=payload, headers=HEADERS)
    assert response.status_code == 200
    assert response.json()["owner_id"] == OWNER
    assert response.json()["source_key"] == payload["source_key"]
    assert response.json()["state"] == "dismissed"
    assert (
        "upsert_risk_review",
        OWNER,
        payload["source_key"],
        "overdue_commitment",
        "dismissed",
        payload["note"],
    ) in insights.calls


def test_risk_review_validates_state_and_source_key(client, doubles) -> None:
    invalid_state = client.post(
        "/api/v1/memory/risk-reviews",
        json={"source_key": "k", "risk_type": "overdue_commitment", "state": "open"},
        headers=HEADERS,
    )
    blank_source = client.post(
        "/api/v1/memory/risk-reviews",
        json={"source_key": "  ", "risk_type": "overdue_commitment", "state": "dismissed"},
        headers=HEADERS,
    )
    assert invalid_state.status_code == 422
    assert blank_source.status_code == 422


def test_list_escalations_passes_filters(client, doubles) -> None:
    _, _, insights = doubles
    response = client.get("/api/v1/memory/escalations?state=accepted&limit=5", headers=HEADERS)
    assert response.status_code == 200
    assert ("escalations", OWNER, "accepted", 5) in insights.calls
