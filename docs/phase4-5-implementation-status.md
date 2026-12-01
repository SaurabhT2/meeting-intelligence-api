# Phase 4–5 Implementation Status

Updated: 2026-11-29

Branch: `feature/phase4-5-executive-memory-agents`

## Phase 4 — Executive Memory and Intelligence

### Implemented and committed

**Executive Memory**
- Owner-private entities for people, accounts, projects and topics.
- Alias and relationship management with meeting provenance.
- Evidence-backed observations with source meeting/transcript, evidence offset, confidence, extraction metadata and review state.
- User review of suggested observations supports confirmation, correction, rejection and explicit removal/change of an entity link.
- Conservative ingestion-time entity suggestions match unique exact canonical names or aliases; ambiguous matches remain unlinked and identities are never auto-merged.
- Interaction timeline with entity links.
- Unified owner-scoped search spans entities, aliases, reviewed observations, decisions, interaction summaries and confirmed open commitments. Cross-meeting Ask combines existing transcript retrieval with Phase 4 memory evidence and preserves source-record identifiers in citations.
- Daily/weekly Executive Briefing API aggregates proposed decisions, open/overdue/due-soon commitments, observations awaiting review and recent interactions.
- Entity-centered meeting preparation returns confirmed observations, active decisions, relationships, linked meeting history and open commitments.
- Existing cross-meeting analysis can identify unanswered questions and contradictory claims across selected meetings; this is evidence-backed analysis, not yet automatic contradiction detection during Decision Ledger ingestion.
- Owner-scoped paginated JSON export covers Executive Memory, Decision Ledger, ingestion runs and Commitment Ledger records/events. Privacy controls support individual observation/decision deletion and explicit full Executive Memory deletion; meetings, transcripts and Commitment Ledger items are intentionally retained by full-memory deletion.
- Privacy controls support individual observation/decision deletion and explicit full Executive Memory deletion (entities, aliases, observations, decisions/revisions, relationships, timeline and ingestion history). Meeting transcripts and Commitment Ledger items are intentionally retained by full-memory deletion.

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
- `DELETE /api/v1/memory`
- `DELETE /api/v1/memory`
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
- Transactional privacy-deletion test: deleting an entity removes aliases/relationships and clears dependent links; deleting a decision removes its immutable revision history and supersession links.
- Transactional privacy-deletion test: deleting an entity removes aliases/relationships and clears dependent links; deleting a decision removes its immutable revision history and supersession links.
- Backend repository tests cover owner-scoped full-memory deletion order, explicit entity unlinking and conservative entity suggestions.
- Earlier Commitment Ledger SQL test validated duplicate action-item ingestion, confirmation, carry-forward, due-date preservation, chain links, closure evidence and lifecycle events.
- All SQL test data was rolled back. The test project currently has zero rows in the new Executive Memory, Decision Ledger, supersession-link and ingestion-run tables. Commitment test rows were also rolled back.
- Backend GitHub Actions passed Ruff lint, Ruff format and Pytest on the expanded Phase 4 API/repository/test changes (run `46251114254`).

### Web implementation

- Added `/memory` Executive Memory workspace with overview, Decision Ledger, Memory Review, People & Projects and Timeline sections.
- Added entity creation, alias management, relationship management, observation confirmation/correction/rejection and entity association.
- Added decision review, revision updates, decision-to-entity linking, implementation/reversal actions, supersession controls/history and owner-confirmed deletion.
- Added unified search results for entities, aliases, observations, decisions, interactions and confirmed commitments; daily/weekly briefing panels; entity-centered meeting preparation; memory export; failed-ingestion retry controls; individual observation/decision deletion and explicit full Executive Memory deletion.
- Added `/commitments` navigation and Commitment Ledger page.

Web changes are committed to the feature branch, but the GitHub Web workflow jobs returned failure with no runner steps/logs. The Web TypeScript check, lint and production build therefore remain unverified. No Vercel deployment was attempted.

### Mobile implementation

- Android now has an Executive Memory navigation destination with a daily/weekly briefing, pending decisions, open commitments, observation review and suggested entity display. The screen supports accepting/rejecting proposed decisions and confirming/rejecting memory observations. The latest entity-suggestion and review-action revision passed Android unit tests, lint, debug APK assembly and 16 KB native-library alignment; the artifact upload step completed successfully.
- iOS now has an Executive Memory navigation destination with daily/weekly briefing selection, decision/commitment/observation summaries, pull-to-refresh, decision accept/reject and observation confirm/reject. Source and Xcode project registration are committed. Swift parser checks passed locally for the changed view and API method snippets, but the iOS workflow has no runner steps/logs, so full Xcode compilation is unverified.

## Remaining Phase 4 work

1. Run the real worker → stored notes artifact → memory/decision/commitment ingestion → authenticated Web review flow using a fresh test meeting. Database and repository tests pass, but the complete worker-to-browser workflow has not yet been exercised.
2. Validate Web lint, TypeScript and production build, then test the authenticated browser workflow. The Web GitHub workflow has not produced runner steps/logs; Vercel deployment remains blocked by the build quota.
3. Consider broader entity candidate ranking beyond the implemented exact canonical-name/alias suggestions. Ambiguous matches remain unlinked and identities are never auto-merged.
4. Add reviewable contradiction candidates during Decision Ledger ingestion. Explicit supersession is implemented, and the existing cross-meeting analysis endpoint detects contradictions on demand, but ingestion-time conflict detection is not yet implemented.
5. Finish iOS build validation. Android Executive Memory and review actions passed unit tests, lint, APK assembly and 16 KB alignment. iOS source and review actions are committed and Swift parser-checked locally, but the macOS workflow has no runner steps/logs; full Xcode compilation remains unverified.
6. Agree and implement the retention policy (retention duration and whether derived commitments are included). Owner-scoped export, individual observation/decision deletion, full Executive Memory deletion and source-meeting cascade behavior are implemented; retention automation and final browser UX sign-off remain.

## Deployment guardrails

- Continue using the Whisper Supabase test project for validation.
- No production database migration or Vercel deployment until separately approved.
- Vercel build quota remains exhausted; commits may show a Vercel status failure, which is not evidence of an application build or runtime failure.
- Keep zero-cost/free-tier infrastructure as the default.

## Phase 4 partial-feature closure (2026-11-30)

Migration `20261130120000_p4_partial_feature_closure.sql` (verified in a local Postgres harness; not yet applied to a Supabase project) and API additions under `/api/v1/memory`:

| Feature | Endpoints |
| --- | --- |
| P4-11 decision conflicts | `GET /decision-conflicts`, `POST /decision-conflicts/scan`, `PATCH /decision-conflicts/{id}`; detection also runs during ingestion |
| P4-16 pending-decision dashboard | `GET /decision-dashboard` |
| P4-21 strategic priorities | `GET/POST /priorities`, `GET/DELETE /priorities/{id}`, `POST /priorities/{id}/transition`, `GET /priorities/{id}/events` |
| P4-22 promise-to-delivery | `GET /promise-delivery` |
| P4-23 cross-meeting risks | `GET /risks` |
| P4-24 escalation suggestions | `GET /escalations`, `POST /escalations/generate`, `PATCH /escalations/{id}` |

Design notes and limits:

- All analytics are deterministic and evidence-linked; no model is called. Outputs are suggestions and never mutate decisions, commitments or priorities.
- Conflict detection is intentionally conservative (shared subject plus negation, an opposing verb pair, or different figures). It will miss subtler contradictions such as differing dates.
- Re-detection never overwrites a user's confirm/dismiss review. Escalations are keyed by trigger and subject, so a dismissed suggestion is not regenerated, and an existing suggestion's severity is not refreshed.
- Escalations are drafts only. No message is sent externally.
- Full-memory export and deletion include the new tables. The 365-day retention job does not yet purge priorities or escalations (conflicts cascade from decisions).
- Still open: applying the migration to a Supabase project, Web UI, real-data quality evaluation, a retention decision for priorities and escalations (see below).

### Local database verification (2026-12-01)

The full 62-migration chain was applied in order to Postgres 16 with pgvector, a small Supabase compatibility shim (`auth`, `storage`, `vault`, roles, stub `pg_cron`/`pg_net`/`supabase_vault`) and PostgREST 12.2.3, and the real FastAPI app and repository classes were driven against it. Harness: `tests/acceptance/phase4_partial_closure/` (see its README). Result: 37 SQL-level checks (RLS isolation between two users, write lockdown for `authenticated` and `anon`, composite-FK cross-tenant protection, priority lifecycle, cascades) and 33 API end-to-end checks passed.

It found and fixed two defects that the unit tests could not see, because their in-memory fakes do not enforce the schema:

1. **Conflict detection never persisted.** `detect_decision_conflict` returned a `shared_terms` key that is not a column, so PostgREST rejected every insert with PGRST204. The ingestion path logs and swallows that error, so conflicts would silently never have been stored. Shared terms are now part of `reasons`, and a regression test pins the candidate keys to the table columns.
2. **A stale priority update hung instead of returning 409.** The RPC raised SQLSTATE `40001`, which PostgREST 12.2.3 treats as retryable, so the request ran until the client timed out. The RPC now raises `PT409` (HTTP 409 immediately); the repository still accepts `40001`.

Not verified: a real Supabase project (this was a shimmed local stack, so Supabase-specific behaviour such as the hosted PostgREST version, the real `auth` schema and the Supabase pooler is untested), real meeting data, detection quality, and any Web UI. The same `40001` pattern exists in four earlier migrations (decision revision conflicts in `20261129092128`, `20261129093249` and `20261129095046`); they were not changed and should be checked against the hosted PostgREST.

Retention: the 365-day job removes decisions, so conflicts are removed with them (verified by cascade). It does not purge `memory_escalations` (their `subject_id` is not a foreign key, so they can outlive a purged decision) or `memory_priorities` (user-authored goals, not meeting-derived; whether they should expire is a policy decision).
