"""Fail-closed policy for the monthly Google Pub/Sub free-tier guardrail.

This module is deliberately independent of cloud APIs. Meter ingestion must supply a
billing-account-wide snapshot whose scope and freshness have been verified.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

GIB = 1024**3
PUBSUB_FREE_TIER_BYTES = 10 * GIB
PUBSUB_STOP_THRESHOLD_BYTES = int(PUBSUB_FREE_TIER_BYTES * 0.85)
PUBSUB_WARNING_THRESHOLD_BYTES = int(PUBSUB_FREE_TIER_BYTES * 0.70)


@dataclass(frozen=True)
class PubSubUsageSnapshot:
    month_key: str
    observed_bytes: int
    observed_at: datetime
    billing_scope_complete: bool
    reconciled: bool
    in_flight_reserve_bytes: int = 0


@dataclass(frozen=True)
class PubSubQuotaDecision:
    state: str
    effective_bytes: int | None
    threshold_bytes: int
    reason: str


def evaluate_pubsub_quota(
    snapshot: PubSubUsageSnapshot | None,
    *,
    current_month_key: str,
    now: datetime | None = None,
    max_snapshot_age_seconds: int = 900,
) -> PubSubQuotaDecision:
    """Return NORMAL/WARNING/TRIPPED/UNKNOWN; UNKNOWN must be enforced as closed."""
    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None or current_time.utcoffset() is None:
        raise ValueError("now must be timezone-aware")

    if snapshot is None:
        return PubSubQuotaDecision(
            "UNKNOWN", None, PUBSUB_STOP_THRESHOLD_BYTES, "snapshot_missing"
        )
    if snapshot.month_key != current_month_key:
        return PubSubQuotaDecision(
            "UNKNOWN", None, PUBSUB_STOP_THRESHOLD_BYTES, "month_mismatch"
        )
    if not snapshot.billing_scope_complete:
        return PubSubQuotaDecision(
            "UNKNOWN", None, PUBSUB_STOP_THRESHOLD_BYTES, "billing_scope_incomplete"
        )
    if not snapshot.reconciled:
        return PubSubQuotaDecision(
            "UNKNOWN",
            None,
            PUBSUB_STOP_THRESHOLD_BYTES,
            "billing_reconciliation_missing",
        )
    if snapshot.observed_at.tzinfo is None or snapshot.observed_at.utcoffset() is None:
        return PubSubQuotaDecision(
            "UNKNOWN",
            None,
            PUBSUB_STOP_THRESHOLD_BYTES,
            "snapshot_timestamp_invalid",
        )

    age_seconds = (current_time - snapshot.observed_at.astimezone(UTC)).total_seconds()
    if age_seconds < 0:
        return PubSubQuotaDecision(
            "UNKNOWN",
            None,
            PUBSUB_STOP_THRESHOLD_BYTES,
            "snapshot_timestamp_in_future",
        )
    if age_seconds > max_snapshot_age_seconds:
        return PubSubQuotaDecision(
            "UNKNOWN", None, PUBSUB_STOP_THRESHOLD_BYTES, "snapshot_stale"
        )
    if snapshot.observed_bytes < 0 or snapshot.in_flight_reserve_bytes < 0:
        return PubSubQuotaDecision(
            "UNKNOWN", None, PUBSUB_STOP_THRESHOLD_BYTES, "usage_value_invalid"
        )

    effective_bytes = snapshot.observed_bytes + snapshot.in_flight_reserve_bytes
    if effective_bytes >= PUBSUB_STOP_THRESHOLD_BYTES:
        return PubSubQuotaDecision(
            "TRIPPED",
            effective_bytes,
            PUBSUB_STOP_THRESHOLD_BYTES,
            "85_percent_threshold_reached",
        )
    if effective_bytes >= PUBSUB_WARNING_THRESHOLD_BYTES:
        return PubSubQuotaDecision(
            "WARNING",
            effective_bytes,
            PUBSUB_STOP_THRESHOLD_BYTES,
            "70_percent_warning_threshold_reached",
        )
    return PubSubQuotaDecision(
        "NORMAL",
        effective_bytes,
        PUBSUB_STOP_THRESHOLD_BYTES,
        "within_operating_threshold",
    )


def pubsub_quota_is_open(decision: PubSubQuotaDecision) -> bool:
    """Only a fresh, complete, reconciled NORMAL/WARNING decision permits Pub/Sub."""
    return decision.state in {"NORMAL", "WARNING"}
