from datetime import UTC, datetime, timedelta

import pytest

from app.meeting_capture.pubsub_quota import (
    GIB,
    PUBSUB_FREE_TIER_BYTES,
    PUBSUB_STOP_THRESHOLD_BYTES,
    PubSubUsageSnapshot,
    evaluate_pubsub_quota,
    pubsub_quota_is_open,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
MONTH = "2026-12"


def snapshot(**overrides):
    values = {
        "month_key": MONTH,
        "observed_bytes": 1 * GIB,
        "observed_at": NOW,
        "billing_scope_complete": True,
        "reconciled": True,
        "in_flight_reserve_bytes": 0,
    }
    values.update(overrides)
    return PubSubUsageSnapshot(**values)


def test_free_tier_and_stop_threshold_are_exact_binary_gib():
    assert PUBSUB_FREE_TIER_BYTES == 10 * 1024**3
    assert PUBSUB_STOP_THRESHOLD_BYTES == int(8.5 * 1024**3)


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (PUBSUB_STOP_THRESHOLD_BYTES - 1, "WARNING"),
        (PUBSUB_STOP_THRESHOLD_BYTES, "TRIPPED"),
        (PUBSUB_STOP_THRESHOLD_BYTES + 1, "TRIPPED"),
    ],
)
def test_threshold_boundary(usage, expected):
    decision = evaluate_pubsub_quota(
        snapshot(observed_bytes=usage),
        current_month_key=MONTH,
        now=NOW,
    )
    assert decision.state == expected
    assert pubsub_quota_is_open(decision) is (expected != "TRIPPED")


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (None, "snapshot_missing"),
        (snapshot(billing_scope_complete=False), "billing_scope_incomplete"),
        (snapshot(reconciled=False), "billing_reconciliation_missing"),
        (snapshot(month_key="2027-01"), "month_mismatch"),
        (snapshot(observed_at=NOW - timedelta(minutes=16)), "snapshot_stale"),
        (snapshot(observed_at=NOW + timedelta(seconds=1)), "snapshot_timestamp_in_future"),
        (snapshot(observed_bytes=-1), "usage_value_invalid"),
        (snapshot(in_flight_reserve_bytes=-1), "usage_value_invalid"),
    ],
)
def test_unknown_conditions_fail_closed(value, reason):
    decision = evaluate_pubsub_quota(value, current_month_key=MONTH, now=NOW)
    assert decision.state == "UNKNOWN"
    assert decision.reason == reason
    assert not pubsub_quota_is_open(decision)


def test_in_flight_reserve_can_trip_the_threshold():
    decision = evaluate_pubsub_quota(
        snapshot(
            observed_bytes=PUBSUB_STOP_THRESHOLD_BYTES - 100,
            in_flight_reserve_bytes=100,
        ),
        current_month_key=MONTH,
        now=NOW,
    )
    assert decision.state == "TRIPPED"
    assert decision.effective_bytes == PUBSUB_STOP_THRESHOLD_BYTES


def test_naive_now_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        evaluate_pubsub_quota(snapshot(), current_month_key=MONTH, now=datetime(2026, 12, 18))
