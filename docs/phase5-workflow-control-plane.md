# Phase 5 — Workflow control plane (initial slice)

## Scope delivered

This is the first Phase 5 foundation slice. It establishes durable, owner-scoped workflow proposals and approval governance. It does **not** execute external actions and does not claim the Phase 5 agent/integration milestone is complete.

## Persistence model

- `workflow_runs`: a durable workflow instance, its trigger, source references, input, status and failure metadata.
- `workflow_actions`: a proposed action, destination, payload, evidence, idempotency key and execution status.
- `workflow_approvals`: one explicit approval decision per action.
- `workflow_audit_events`: append-only audit records containing actor, event, details and evidence.

All tables are owner-scoped with RLS. The API uses the server-side Supabase service-role credential; clients never receive it. Authenticated users have read-only access through owner policies. Audit events cannot be updated or deleted by the service role.

## State transitions

- Proposal: run `awaiting_approval`, action `pending_approval`, approval `pending`.
- Approve: run and action `approved`, approval `approved`.
- Reject: run `cancelled`, action `rejected`, approval `rejected`.
- Expired approval: run `cancelled`, action `cancelled`, approval `expired`.
- Approval decisions are atomic and only a pending approval can be decided.
- Idempotency keys are owner-scoped. Replays return the original action; reuse with a different request hash is rejected.

Approval is **not execution**. The scheduled worker now claims approved internal draft actions and signed webhook deliveries. External email, calendar, task and CRM execution still requires provider-specific adapters and credentials. Compensation is proposed as a new approval-gated action rather than assuming that an external side effect can always be reversed.

## API

- `POST /api/v1/workflows/actions` — create an action proposal and approval request.
- `GET /api/v1/workflows/actions` — list owner-scoped actions, optionally filtered by status.
- `GET /api/v1/workflows/approvals` — list pending or decided approvals.
- `POST /api/v1/workflows/approvals/{approval_id}/decision` — approve or reject.
- `GET /api/v1/workflows/audit` — inspect audit history, optionally for one action.

Every proposal must include an idempotency key. Evidence is stored with the action so a reviewer can inspect the grounding before approval.

## Safety invariants

1. External destinations (email, calendar, task manager, CRM, webhook and MCP) are represented as proposals only.
2. No message is sent and no external system is changed by this slice.
3. Every action requires explicit approval; the API has no auto-approve path.
4. The owner ID comes from the authenticated bearer token, never the request body.
5. Approval and audit writes happen in the same database transaction.
6. Rejected or expired actions cannot be treated as approved.
7. Audit history is append-only for the application service role.

## Validation

- Supabase migration applied to the Whisper test project.
- SQL smoke tests run in a transaction and rolled back:
  - create proposal + pending approval + audit event;
  - idempotent replay returns the same action;
  - approval updates approval/action/run atomically;
  - rejection updates approval/action/run atomically;
  - same key with a different payload hash is rejected;
  - expired approval transitions to expired/cancelled.
- Confirmed zero persisted workflow test rows after rollback.
- Backend Python CI remains to be run; the Vercel status check currently reports the existing build-rate-limit condition. No deployment was triggered.

## Next implementation slice

1. Finish provider-specific OAuth adapters and approved external execution for Calendar, Email, task/project and CRM systems.
2. Add FCM/Web Push delivery; in-app reminder generation is already scheduled.
3. Run cross-platform My Actions and agent workflows through Web, Android and iOS.
