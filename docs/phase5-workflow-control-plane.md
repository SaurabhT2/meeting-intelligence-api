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

## Google Workspace integration slice

- Start OAuth with authenticated `POST /api/v1/integrations/oauth/google/start`.
- Complete the authorization-code callback at `GET /api/v1/integrations/oauth/google/callback`.
- OAuth state is random, hashed at rest, single-use, and expires after ten minutes. PKCE uses S256.
- Requested scopes are limited to OpenID profile/email, Gmail send, and Google Calendar event creation.
- Gmail and Calendar credentials are stored together in Supabase Vault; connection metadata exposes only provider, status, granted scopes, and the verified account email.
- The worker supports only `send_email` for destination `email` and `create_calendar_event` for destination `calendar`. Both are executed only after the workflow approval claim has moved the action into the worker queue.
- No read-mail, inbox search, event listing, attendee response, or event deletion scope is requested or implemented.
- Configure `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `GOOGLE_OAUTH_REDIRECT_URI` in the API runtime. The redirect URI must exactly match the Google Cloud OAuth client registration.
- Apply the migration `20261207190000_p5_google_workspace_oauth_state.sql` before enabling the OAuth endpoints.
- Automated tests cover PKCE URL generation, Gmail message construction, Calendar event creation, and worker dispatch. Live Google OAuth and provider-side execution still require a configured Google Cloud OAuth client and a consenting account.
