# Phase 5 implementation status — V2.2

## Roadmap coverage

The master roadmap defines P5-01–P5-10 as eleven specialist agents: Meeting, Executive, Account, Project, Decision, Commitment, Follow-up, Briefing, Research, Workflow and Escalation. It then defines P5-11–P5-22 for My Actions, reminders, calendar/email/task/CRM integrations, approved follow-up execution, carry-forward, ICS, webhooks, MCP and approval/audit/rollback.

## Implemented in this branch

- Evidence-grounded agent API for all eleven specialist roles. It uses the existing local OpenAI-compatible MeetingQA service and owner-scoped meeting, memory, decision and commitment evidence. Citations are validated by the shared QA service.
- Agent-generated follow-up/workflow recommendations can create a durable internal action proposal. Every proposal requires explicit approval and retains evidence.
- Unified cross-meeting My Actions endpoint joins open confirmed commitments with pending workflow approvals and workflow actions. Due-state grouping uses the user's configured IANA timezone.
- Notification preferences include timezone, reminders, push preference and reminder lead days. The database cron job enqueues in-app reminders for confirmed open commitments. Users can read or dismiss notifications.
- Push subscription registration endpoints exist for Web, Android and iOS. **Push delivery is not active** until an FCM/Web Push sender and provider credentials are configured.
- Calendar export generates an authenticated ICS file with meeting events and open commitments as VTODO entries.
- Integration registry lists Calendar, Email, task/project and CRM providers. Provider-specific OAuth adapters and external action execution are not implemented yet; no provider is represented as connected.
- Owner-created HTTPS webhooks use a random signing key stored in Supabase Vault. Workflow audit events enqueue deliveries; the worker signs payloads with HMAC-SHA256, rejects non-public targets, uses delivery leases and retries.
- Permission-scoped JSON-RPC MCP endpoint exposes owner-scoped actions, commitments, decisions, memory search and approval-gated workflow proposals.
- Workflow worker claims only approved internal actions. It prepares follow-up drafts for user review; it does not send email or modify external systems. Webhook deliveries are processed separately.
- Database has workflow action attempts, worker leases, retry backoff, notification preferences/outbox, push subscriptions, integration registry, webhook subscriptions and webhook delivery state.
- All Phase 5 database migrations are applied to the Whisper test Supabase project only.

## API surface

- `GET /api/v1/agents`
- `POST /api/v1/agents/{agent_name}/run`
- `GET /api/v1/workflows/my-actions`
- `GET /api/v1/notifications`
- `GET|PUT /api/v1/notifications/preferences`
- `PATCH /api/v1/notifications/{notification_id}`
- `POST|DELETE /api/v1/notifications/push-subscriptions`
- `GET /api/v1/calendar/ics`
- `GET /api/v1/integrations/providers`
- `GET|POST /api/v1/integrations/webhooks`
- `DELETE /api/v1/integrations/webhooks/{webhook_id}`
- `POST /api/v1/mcp` — JSON-RPC initialize, tools/list and tools/call
- Supabase Edge Function `phase5-workflow-worker` — scheduled internal action and signed webhook worker
- `GET /api/v1/workflows/actions/{id}/attempts` — execution attempt history
- `POST /api/v1/workflows/actions/{id}/rollback` — propose an approval-gated compensating action
- Existing workflow proposal, approval and audit endpoints under `/api/v1/workflows`

## Automated worker

The test project now has an active Supabase Edge Function, `phase5-workflow-worker`, invoked by `pg_cron` every minute through `pg_net`.

- The invocation token is generated inside PostgreSQL, stored in Supabase Vault and never committed to source control.
- The Edge Function endpoint has JWT verification disabled only because the cron invocation uses a separate Vault-backed token validated by a service-role-only RPC.
- Each invocation processes up to five approved internal actions and five signed webhook deliveries.
- Worker leases, bounded retries, expired-lease recovery and exhausted-attempt cleanup are enforced in PostgreSQL.
- The worker only prepares internal follow-up drafts and sends configured signed webhooks. It does not send email or modify calendar/task/CRM systems.
- The Python worker in `app/jobs/workflow_worker.py` remains available for local development and deterministic tests; it is not required for scheduled test-project processing.

## Safety boundaries

1. Owner identity always comes from the authenticated bearer token.
2. Agent answers are grounded in owner-scoped records and require validated citations.
3. Agents cannot silently close commitments, supersede decisions or send messages.
4. Carry-forward remains user-reviewed through the Commitment Ledger API.
5. Every consequential workflow proposal requires explicit approval and creates an audit trail.
6. Workflow retries use leases, idempotency and bounded exponential backoff.
7. Webhooks require HTTPS, HMAC signing, public target validation, event subscriptions and delivery audit state.
8. No third-party OAuth credentials or provider tokens are stored in application tables; integration metadata stores a Vault secret reference only.
9. Push endpoints can be registered, but push delivery is intentionally disabled until the push provider is configured.
10. No production database migration or deployment is part of this branch.

## Validation still required before calling Phase 5 release-complete

- Run backend Ruff and Pytest CI against this exact branch head and resolve any failures.
- Exercise API endpoints with authenticated test users, including cross-owner isolation.
- Verify actual webhook delivery to a controlled HTTPS receiver (the signed worker and Vault lookup are implemented; live external receiver delivery remains untested).
- Test compensation execution for each external connector once those connector adapters are configured.
- Integrate the new My Actions and notifications APIs into Web, Android and iOS and run platform builds.
- Configure and test one real Calendar OAuth provider, one Email provider, one task/project provider and one CRM provider. The framework is present; provider credentials and user consent are not.
- Configure FCM/Web Push delivery and verify delivery on a real device/browser.
- Run the full meeting → memory/commitment → agent → proposal → approval → worker → audit workflow.
