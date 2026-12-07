# Phase 5 — Workflow control plane and compensation

## Approval and execution

Workflow proposals are owner-scoped, idempotent and approval-gated. A successful original action is never rewritten as rolled back merely because a compensation was requested.

## Compensation contract

- A compensation is a new action with its own approval, idempotency key, lease, attempt history and audit trail.
- The compensation action type must be `compensate_<original_action_type>`; its destination must match the original action.
- The worker loads the original action under the same owner and validates the action-type/destination pairing before any inverse operation.
- Reversible handlers are injected by the pair `(destination, original_action_type)`. A handler must return `outcome: reversed` only after the provider confirms the inverse operation.
- If no handler is registered, the outcome is ambiguous, or the provider call fails after submission, the worker records `manual_reconciliation_required` and fails the compensation action with `COMPENSATION_MANUAL_REQUIRED`. The original action remains `succeeded`; no false rollback is recorded. A new compensation proposal is allowed only after this explicit manual-recovery state, and it must use a fresh idempotency key.
- If an external compensation worker lease expires, the database marks its outcome unknown, fails the compensation action and records manual reconciliation. The lease is never automatically reclaimed, because the provider may already have applied the inverse.
- The internal follow-up-draft adapter uses a transactional database function to revoke the prepared draft while retaining its original result and evidence.
- A confirmed inverse transitions the original action and run to `rolled_back`, retains the result, and appends `action.execution_rolled_back`.
- The worker claims approved compensation actions across destinations, while ordinary external actions remain unclaimable by the generic worker.
- Manual recovery appends `action.compensation_manual_required` and retains the original success state and provider evidence.

## API

- `POST /api/v1/workflows/actions/{action_id}/rollback` — propose a compensation; it does not execute it.
- `POST /api/v1/workflows/approvals/{approval_id}/decision` — approve or reject the compensation as a separate action.
- `GET /api/v1/workflows/actions/{action_id}/attempts` — inspect attempts.
- `GET /api/v1/workflows/audit?action_id=...` — inspect append-only audit history.

## Provider adapter requirements

A provider adapter must:
1. Verify the original provider-side object belongs to the authenticated owner/account.
2. Use the provider's stable object ID from the original execution result.
3. Use the compensation action ID as an idempotency key where the provider supports it.
4. Return `reversed` only after provider confirmation.
5. Return `manual_required` for irreversible operations (for example, a sent email) or ambiguous timeouts. It must not automatically replay an inverse operation whose outcome is unknown.

No provider credentials are embedded in the generic worker. No deployment or production database mutation is performed by this change.
