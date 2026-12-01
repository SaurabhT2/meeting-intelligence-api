# Changes

## 2026-11-30 — Phase 6 completion: venues, in-record map, conference/offsite mode

- P6-03: user-curated venue library. Venues are created from the caller's own consented snapshots and stored at approximate precision only. Proximity suggestions use only the caller's own venues and are never applied automatically. No third-party geocoder is used.
- P6-04: tile-free map view model for a meeting (plot positions, scale bar, uncertainty radius, straight-line distance, shared handoff disclosure). Coordinates are not sent to any map provider by the API.
- P6-08: conference/offsite events grouping explicitly attached meetings, with a timezone-aware per-day briefing and an optional `event_id` filter on the travel timeline.
- Venue and event tables are API-written only (service role); authenticated users have read-only RLS access.
- Export and delete-all now include venues, events and event membership; deleting a meeting or event never deletes the other.
- Unexpected location errors no longer return raw exception text to clients.
- Added unit, route and transactional SQL acceptance tests.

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

## 2026-11-29 — Phase 6 location intelligence

- Added global and per-meeting location consent with separate exact-precision opt-in.
- Added start/end snapshot APIs, approximate-coordinate rounding, optional venue labels and idempotency.
- Added owner-scoped location search, explicit account/project association, location-aware briefings and travel timeline.
- Added independent location export and deletion without touching meeting content.
- Added owner-scoped RLS, database consent enforcement and API JWT ownership checks.
