# Changes

## 2026-11-29 — Phase 5 workflow and agent foundation

- Added evidence-grounded specialist agent endpoints and approval-gated draft proposals.
- Added unified My Actions API over the existing Commitment Ledger.
- Added timezone-aware reminder preferences, in-app notification outbox and scheduled reminder enqueue.
- Added calendar ICS export.
- Added integration registry, Vault-backed HMAC webhooks and delivery worker.
- Added permission-scoped MCP JSON-RPC tools.
- Added workflow action leases, attempts, retries, compensating-action proposals and worker processing for internal draft actions.
- Deployed a Supabase Edge worker to the Whisper test project and scheduled it every minute with pg_cron/pg_net; the invocation token is Vault-backed.
- Added API and worker contract tests.

See [Phase 5 implementation status](docs/phase5-implementation.md) for current scope and outstanding release gates.
