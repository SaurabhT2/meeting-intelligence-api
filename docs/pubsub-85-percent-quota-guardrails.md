# Pub/Sub 85% Monthly Quota Guardrail

## Decision

Retain Google Workspace Events + Pub/Sub for event-driven Google Meet capture, but do not activate production resources until the quota-control path has been implemented and independently verified.

The operational shutdown threshold is **85% of the 10 GiB/month Pub/Sub Message Delivery Basic free-tier allowance (8.5 GiB)**. This is a circuit-breaker threshold, not a provider-enforced billing cap. The allowance is shared at billing-account scope, not per MI project or user.

## Non-negotiable constraints

- MI must not intentionally consume Pub/Sub beyond the 85% threshold.
- Unknown, stale, incomplete, or unavailable usage data means closed: no new subscriptions, no subscription renewals, and no new Pub/Sub-dependent work.
- No production topic, subscription, push endpoint, or event subscription may be provisioned as part of implementation/testing.
- Do not enable billing, change billing accounts, or create paid infrastructure.
- Preserve non-Pub/Sub MI features and already-ingested transcripts when the circuit breaker trips.
- Never represent an application-level threshold as a guaranteed zero-charge cap.

## Required usage authority

The 10 GiB allowance is shared by every project attached to the applicable Cloud Billing account. A project-local counter is insufficient unless the billing account is dedicated to MI and all Pub/Sub usage on it is accounted for.

Before enabling production, prove that the usage source:
1. Covers all projects on the billing account that consume the relevant Pub/Sub SKU.
2. Measures the same billable usage dimensions as Pub/Sub Message Delivery Basic, including publish and delivery throughput.
3. Can provide a timestamped, month-to-date aggregate and expose its known reporting delay.
4. Can be reconciled against Cloud Billing reports/exports for the same billing account and SKU.
5. Has an explicit freshness SLO and a conservative safety margin for reporting lag, in-flight messages, and shutdown propagation.

Cloud Billing reports/exports are reconciliation sources, not assumed real-time enforcement signals. Cloud Monitoring metrics may be used for faster estimates only after their semantics, aggregation scope, and lag have been verified against billing data.

## Circuit-breaker policy

Use a single billing-account-scoped quota state, not per-user quotas.

- NORMAL: fresh, complete usage snapshot and conservative projected consumption below 8.5 GiB.
- WARNING: configurable notification levels before 85%; notify the operator and affected MI users.
- TRIPPED: measured or conservatively projected month-to-date usage reaches 8.5 GiB. Atomically block new subscriptions and renewals; stop initiating Pub/Sub-dependent publishing/work.
- UNKNOWN: no verified source, missing projects, stale snapshot, reconciliation mismatch, or metering failure. Behave as TRIPPED.
- RESET_PENDING: a new calendar month has begun, but fresh month-to-date usage and billing-account scope have not yet been verified. Remain closed.
- NORMAL may resume only after the new month is verified and an explicit health check confirms the meter is fresh and complete.

A trip must be durable and idempotent. A request must re-check the guard immediately before each Pub/Sub side effect. The create/renew paths must not rely solely on a UI status or a scheduled job.

## Enforcement points

The following paths require the same central guard:

1. Authenticated Google Meet subscription creation.
2. Authenticated subscription renewal.
3. Automated renewal cron, checked before enumerating and again before each provider renewal.
4. Pending-operation completion, so an operation cannot become active while the circuit is closed.
5. Pub/Sub ingress and downstream processing admission. While the circuit is closed, authenticate and parse the push, then acknowledge-and-drop it with HTTP 202 rather than return 503; retries would create additional delivery throughput charges. This intentionally pauses event capture and loses those not-yet-persisted event notifications. Already-ingested transcripts remain intact.
6. Any future topic/subscription provisioning or publisher path.

Do not delete active Google subscriptions automatically on trip without an explicit lifecycle decision. Block renewals and allow existing subscriptions to expire naturally; if the user-approved operational policy later requires immediate deletion, implement and test that separately.

## Data model and observability

Persist one quota-control record per billing-account identity (never expose billing account IDs to end users). It should include:

- calendar month key and reset boundary;
- free-tier allowance bytes and 85% threshold bytes;
- observed bytes, conservative reserved/in-flight margin, and effective bytes;
- source name, source timestamp, freshness deadline, scope completeness, and reconciliation status;
- state (normal, warning, tripped, unknown, reset_pending);
- trip timestamp and reason;
- last successful reconciliation and audit history.

The user-facing MI status should show allowance, observed usage, conservative effective usage, remaining headroom to 8.5 GiB, last updated time, and whether event-driven capture is available. Do not show false precision when usage is estimated or stale.

## Implementation sequence

1. Identify the actual Google Cloud project and billing account; read-only inspection only.
2. Verify whether a billing-account-wide usage source with adequate freshness is available without enabling billable services.
3. Implement a pure quota policy/state machine and exhaustive unit tests.
4. Add durable quota state and repository operations.
5. Enforce the central guard at every Pub/Sub side-effect boundary.
6. Add internal metering ingestion/reconciliation only after its cost and freshness characteristics are verified.
7. Add dashboard/status and user notifications.
8. Run unit, integration, security, and CI acceptance tests with mocked metering. Confirm no cloud resources are created.
9. Production activation requires a separate explicit approval after the usage authority and residual risk are documented.

## Acceptance criteria

- 8.5 GiB is represented in bytes using an unambiguous binary GiB conversion.
- Exactly-at-threshold and above-threshold usage trips the circuit.
- Missing, stale, incomplete, mismatched, or future-dated meter snapshots fail closed.
- Month rollover does not reopen the circuit until the new month is verified.
- Concurrent requests cannot bypass a durable trip.
- Create, renew, cron, pending completion, and ingress all enforce the same policy.
- No test provisions or contacts a real Pub/Sub resource.
- Non-Pub/Sub MI workflows remain available.
- UI and API distinguish measured, estimated, stale, and unavailable usage.
- Documentation explicitly states that the 85% circuit breaker is not a provider-enforced hard billing cap and cannot eliminate charges already incurred or delayed usage reporting.

## Current implementation status

The existing Google Workspace Events integration code is merged but dormant. PR #116 now adds a private durable quota-control table, a fail-closed gate RPC, a service-role-only snapshot writer, and API checks at subscription create, pending-operation completion, manual renewal, renewal cron, and Pub/Sub ingress. Unknown or unavailable meter state blocks create/renew/activation; authenticated ingress is acknowledged and dropped while closed to avoid redelivery charges. The migration is in the PR and has not been applied to the live Supabase project. The meter writer is not connected to a provider-backed source: billing-account identity, full project/SKU coverage, reporting lag, and reconciliation remain unverified. The seeded scope therefore remains UNKNOWN. No production Pub/Sub resource or subscription is to be created, and production activation remains blocked.
