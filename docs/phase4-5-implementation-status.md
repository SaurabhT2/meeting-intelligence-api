# Phase 4–5 Implementation Status

Updated: 2026-11-29

Branch: `feature/phase4-5-executive-memory-agents`

## Phase 4 — first implementation slice

### Committed

- Added the additive migration `20261129210000_p4_executive_memory_foundation.sql`.
- Added owner-private relational foundations for:
  - memory entities (person, account, project, topic);
  - entity aliases;
  - typed entity relationships with optional meeting provenance and validity dates;
  - evidence-backed observations with transcript/meeting references, evidence offsets, confidence, extraction metadata, and review state;
  - interaction timeline entries and entity links.
- Enabled RLS and owner policies on all new tables.
- Added explicit table grants and indexes for owner-scoped retrieval.
- Added FastAPI contracts, a service-role-only PostgREST repository adapter, and authenticated API routes for entity and alias management plus observation review.
- Added API contract tests for authentication, entity type validation, and correction requirements.
- Added mocked PostgREST repository tests for owner filters, authenticated owner assignment, review updates, idempotent ingestion, relationship queries and timeline filtering.
- Added a structured-notes ingestion service that maps decisions, action-item candidates, key points and open questions into suggested memory observations.
- Added deterministic source keys so retried ingestion does not duplicate observations.
- Connected the local meeting-notes worker to persist observations and upsert one interaction timeline entry per meeting.
- Exposed relationship CRUD and timeline read endpoints under the authenticated memory API.
- The ingestion step deliberately does not guess people, accounts or relationships; entity resolution remains a separate step.

### API surface

- `GET /api/v1/memory/entities`
- `POST /api/v1/memory/entities`
- `PATCH /api/v1/memory/entities/{entity_id}`
- `DELETE /api/v1/memory/entities/{entity_id}`
- `GET /api/v1/memory/entities/{entity_id}/aliases`
- `POST /api/v1/memory/entities/{entity_id}/aliases`
- `GET /api/v1/memory/observations`
- `PATCH /api/v1/memory/observations/{observation_id}/review`
- `GET /api/v1/memory/relationships`
- `POST /api/v1/memory/relationships`
- `DELETE /api/v1/memory/relationships/{relationship_id}`
- `GET /api/v1/memory/timeline`

All repository operations include the authenticated owner ID. The service-role credential remains server-side.

### Decision Ledger slice — committed

- Added `memory_decisions` as the current decision projection and `memory_decision_revisions` as the append-only history.
- Added transactional database RPCs for initial decision creation and revision append. Revision appends lock the current decision row and require the caller's expected revision number, preventing silent lost updates.
- Each revision snapshots the decision title, text, lifecycle status, change note, and meeting/transcript/evidence provenance.
- Revision rows reject direct updates and deletes. Parent/account cascade deletion remains permitted for privacy deletion.
- RPC execution is revoked from public, anon and authenticated roles; only the server-side service role can execute these owner-ID-parameterized functions. API routes obtain owner ID from the authenticated account, never from request payload.
- Added authenticated routes:
  - `GET /api/v1/memory/decisions` (optional `status` filter)
  - `POST /api/v1/memory/decisions`
  - `GET /api/v1/memory/decisions/{decision_id}`
  - `GET /api/v1/memory/decisions/{decision_id}/revisions`
  - `POST /api/v1/memory/decisions/{decision_id}/revisions`
- Added mocked repository tests and API/schema contract tests. They are authored but have not been executed.

## Validation status

- GitHub source review completed for the new files and router integration.
- Automated Python tests have **not yet been executed** in this work session; test files now cover the ingestion mapper and mocked persistence/query behavior.
- Database migration has **not been applied** to any Supabase project.
- Cross-account/RLS integration tests and source-deletion tests remain open.
- Vercel status is failing because the project has hit its build-rate quota; this is expected and is not treated as an application test result.
- No preview or production deployment was initiated.

## Next implementation slice

1. Add reviewed entity resolution and link timeline entries to confirmed people, accounts and projects.
2. Add SQL/RLS integration tests, including cross-account access and source deletion behavior.
3. Add explicit supersession links and contradiction detection across decisions; the append-only revision ledger is now in place.
4. Integrate commitments with the existing `action_items` table, preserving owner, due date, carry-forward and closure evidence.
5. Add a recoverable ingestion job/status so memory ingestion failures can be retried without regenerating meeting notes.

## Guardrails

- Personal memory remains private to its owner.
- Extracted observations remain suggestions until reviewed.
- No persistent voiceprints in the default path.
- No production database mutation or Vercel deployment under the current quota hold.
