from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.meeting_capture import require_pubsub_quota_open


class FakeQuotaRepository:
    def __init__(self, decision=None, error=None):
        self.decision = decision or {"state": "NORMAL"}
        self.error = error

    def get_pubsub_quota_gate(self):
        if self.error:
            raise self.error
        return self.decision


@pytest.mark.parametrize("state", ["NORMAL", "WARNING"])
def test_quota_gate_allows_only_explicit_open_states(state):
    decision = require_pubsub_quota_open(FakeQuotaRepository({"state": state}))
    assert decision["state"] == state


@pytest.mark.parametrize("state", ["TRIPPED", "UNKNOWN", "RESET_PENDING", None])
def test_quota_gate_rejects_closed_or_missing_states(state):
    with pytest.raises(HTTPException) as exc:
        require_pubsub_quota_open(FakeQuotaRepository({"state": state}))
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "PUBSUB_QUOTA_CIRCUIT_CLOSED"


def test_quota_gate_fails_closed_when_persistence_is_unavailable():
    with pytest.raises(HTTPException) as exc:
        require_pubsub_quota_open(FakeQuotaRepository(error=RuntimeError("db unavailable")))
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "PUBSUB_QUOTA_STATE_UNAVAILABLE"


def test_quota_gate_fails_closed_when_repository_has_no_gate_method():
    with pytest.raises(HTTPException) as exc:
        require_pubsub_quota_open(SimpleNamespace())
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "PUBSUB_QUOTA_STATE_UNAVAILABLE"
