# Phase 4–5 Implementation Status

Updated: 2026-11-29

Branch: `feature/phase4-5-executive-memory-agents`

## Phase 4 — Executive Memory and Intelligence

### Implemented and committed

**Executive Memory**
- Owner-private entities for people, accounts, projects and topics.
- Alias and relationship management with meeting provenance.
- Evidence-backed observations with source meeting/transcript, evidence offset, confidence, extraction metadata and review state.
- User review of suggested observations; a confirmed observation can be attached to a selected entity and its meeting timeline.
- Interaction timeline with entity links.
- Owner-scoped keyword search across observations, decisions and meeting summaries. The cross-meeting Ask flow also combines the existing semantic/hybrid meeting retrieval with Executive Memory and Commitment evidence, then ranks and cites evidence with source meeting and timestamp references.
- Daily/weekly Executive Briefing API aggregates proposed decisions, open/overdue/due-soon commitments, observations awaiting review and recent interactions.
- Entity-centered meeting preparation returns confirmed observations, active decisions, relationships, linked meeting history and open commitments.
- Existing cross-meeting analysis can identify unanswered questions and contradictory claims across selected meetings; this is evidence-backed analysis, not yet automatic contradiction detection during Decision Ledger ingestion.
- Owner-scoped paginated JSON export covers Executive Memory, Decision Ledger, ingestion runs and Commitment Ledger records/events.

**Decision Ledger**
- `memory_decisions` is the current decision projection; `memory_decision_revisions` is append-only history.
- Meeting-notes worker now extracts decisions as proposed ledger records, with meeting/transcript/evidence provenance.
- Deterministic source keys and a service-role-only ingestion RPC prevent duplicate decision creation on retries.
- Revision writes use optimistic concurrency and reject stale expected revision numbers.
- Explicit supersession links connect an accepted newer decision to an accepted/implemented previous decision. Superseding the previous decision and appending its revision are transactional.
- Decisions can be linked to a person/account/project through a revisioned entity association; entity ID is preserved in decision revision snapshots.
- Supersession link reads are owner-scoped.

**Commitment Ledger**
- Uses existing `public.action_items` as the operational source of truth; no parallel commitment table.
- Idempotent ingestion, suggested/confirmed/rejected review, carry-forward, due-date preservation, evidence-backed closure and owner-scoped lifecycle events.
- Authenticated Commitment Ledger Web page with filters, review actions, closure evidence, carry-forward and history.

**Ingestion reliability**
- Durable `memory_ingestion_runs` tracks status, attempts, extracted counts, errors and timestamps by owner/artifact.
- Worker marks ingestion succeeded or failed without regenerating meeting notes.
- Failed runs can be retried from the original stored meeting artifact; observation, decision and timeline writes are idempotent/upsert-safe.
- Composite foreign keys enforce that ingestion runs cannot reference another owner's artifact or transcript.

### API surface added or extended

- `GET/POST /api/v1/memory/entities`
- `PATCH/DELETE /api/v1/memory/entities/{entity_id}`
- `GET/POST /api/v1/memory/entities/{entity_id}/aliases`
- `GET /api/v1/memory/observations`
- `PATCH /api/v1/memory/observations/{observation_id}/review`
- `DELETE /api/v1/memory/observations/{observation_id}`
- `GET/POST /api/v1/memory/relationships`
- `DELETE /api/v1/memory/relationships/{relationship_id}`
- `GET /api/v1/memory/timeline`
- `GET/POST /api/v1/memory/decisions`
- `GET /api/v1/memory/decisions/{decision_id}`
- `GET /api/v1/memory/decisions/{decision_id}/revisions`
- `POST /api/v1/memory/decisions/{decision_id}/revisions`
- `POST /api/v1/memory/decisions/{decision_id}/supersede`
- `DELETE /api/v1/memory/decisions/{decision_id}` (also removes its revision history and decision links)
- `GET /api/v1/memory/decision-links`
- `GET /api/v1/memory/aliases`
- `GET /api/v1/memory/search?q=...`
- `GET /api/v1/memory/briefing?period=day|week`
- `GET /api/v1/memory/meeting-prep?entity_id=...`
- `GET /api/v1/memory/export`
- `GET /api/v1/memory/ingestion-runs`
- `POST /api/v1/memory/ingestion-runs/{run_id}/retry`
- Existing Commitment API remains under `/api/v1/commitments`.

All write operations derive owner ID from the authenticated account. Service-role credentials remain server-side; privileged RPC execution is not granted to authenticated clients.

### Database migrations applied to the Whisper test project

Project: `nxkooahxizfbqgrsnvjd` (ap-south-1)

- `p4_action_item_commitment_ledger`
- `p4_action_item_commitment_fk_indexes`
- `p4_executive_memory_foundation`
- `p4_memory_ingestion_idempotency`
- `p4_decision_ledger`
- `p4_decision_ingestion_idempotency`
- `p4_decision_supersession`
- `p4_memory_ingestion_recovery`
- `p4_memory_ingestion_owner_fk`
- `p4_memory_fk_indexes_and_search_path`
- `p4_decision_entity_revision`

RLS is enabled on the new owner-private tables. Authenticated users receive owner-scoped read policies where intended; privileged writes and RPCs are service-role-only. Ingestion run source references are protected by composite owner-matched foreign keys.

### Validation completed

- Transactional SQL test: decision creation and initial revision.
- Transactional SQL test: duplicate decision ingestion returns the same row and does not create another revision.
- Transactional SQL test: stale decision revision is rejected.
- Transactional SQL test: accepted decision supersession creates an explicit link, marks the previous decision superseded and appends its next revision.
- Transactional SQL test: ingestion-run identity is stable across retries, attempt count increments, and terminal metrics are persisted.
- Transactional SQL test: cross-owner artifact and transcript references are rejected by composite foreign keys.
- Transactional RLS test: authenticated owner A can see only owner A rows across entities, aliases, relationships, observations, timelines, timeline links, decisions, revisions, supersession links and ingestion runs; owner B rows remain invisible.
- Transactional source-deletion test: deleting a source meeting cascades through its observations, timeline, decisions, revisions, supersession links and ingestion runs.
- Earlier Commitment Ledger SQL test validated duplicate action-item ingestion, confirmation, carry-forward, due-date preservation, chain links, closure evidence and lifecycle events.
- All SQL test data was rolled back. The test project currently has zero rows in the new Executive Memory, Decision Ledger, supersession-link and ingestion-run tables. Commitment test rows were also rolled back.
- Backend GitHub Actions passed Ruff lint, Ruff format and Pytest on the expanded Phase 4 API/repository/test changes (run for commit `14554302095acb3f5091df1e2d6aa6f076f70d85`).

### Web implementation

- Added `/memory` Executive Memory workspace with overview, Decision Ledger, Memory Review, People & Projects and Timeline sections.
- Added entity creation, alias management, relationship management, observation confirmation/correction/rejection and entity association.
- Added decision review, revision updates, decision-to-entity linking, implementation/reversal actions, supersession controls/history and owner-confirmed deletion.
- Added unified search results for entities, observations, decisions, interactions and confirmed commitments; daily/weekly briefing panels; entity-centered meeting preparation; memory export; failed-ingestion retry controls; and observation/decision deletion.
- Added `/commitments` navigation and Commitment Ledger page.

Web changes are committed to the feature branch, but the GitHub Web workflow jobs returned failure with no runner steps/logs. The Web TypeScript check, lint and production build therefore remain unverified. No Vercel deployment was attempted.

### Mobile implementation

- Android now has an Executive Memory navigation destination with a daily/weekly briefing, pending decisions, open commitments, observation review and suggested entity display. The screen supports accepting/rejecting proposed decisions and confirming/rejecting memory observations. An earlier revision passed unit tests, lint, debug APK assembly and 16 KB native-library alignment; the latest entity-suggestion UI revision has passed unit tests and is running lint/APK validation.
- iOS now has an Executive Memory navigation destination with daily/weekly briefing selection, decision/commitment/observation summaries, pull-to-refresh, decision accept/reject and observation confirm/reject. Source and Xcode project registration are committed, but the iOS workflow has not produced runner steps or build logs, so compilation is unverified.

## Remaining Phase 4 work

1. Run the real worker → stored notes artifact → memory/decision/commitment ingestion → authenticated Web review flow using a fresh test meeting. Database and repository tests pass, but the complete worker-to-browser workflow has not yet been exercised.
2. Validate Web lint, TypeScript and production build, then test the authenticated browser workflow. The Web GitHub workflow has not produced runner steps/logs; Vercel deployment remains blocked by the build quota.
3. Extend conservative entity matching with broader candidate ranking and reviewable identity suggestions. Exact unique canonical-name/alias matches are now suggested during ingestion; ambiguous matches remain unlinked and identities are never auto-merged.
4. Add reviewable contradiction candidates during Decision Ledger ingestion. Explicit supersession is implemented, and the existing cross-meeting analysis endpoint detects contradictions on demand, but ingestion-time conflict detection is not yet implemented.
5. Finish mobile validation and interactions: Android Executive Memory overview passed unit tests, lint and debug APK assembly; iOS overview is committed but its macOS workflow has no runner steps/logs. Add mobile observation review and decision/commitment actions after build validation.
6. Define and validate product-level retention policy and user-facing deletion/export lifecycle. Owner-scoped export, individual observation/decision deletion and source-meeting cascade behavior are implemented and tested; retention policy and full browser UX still need sign-off.

## Deployment guardrails

- Continue using the Whisper Supabase test project for validation.
- No production database migration or Vercel deployment until separately approved.
- Vercel build quota remains exhausted; commits may show a Vercel status failure, which is not evidence of an application build or runtime failure.
- Keep zero-cost/free-tier infrastructure as the default.
