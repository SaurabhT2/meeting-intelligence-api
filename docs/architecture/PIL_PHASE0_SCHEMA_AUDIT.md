# PIL Phase 0 — Existing-System Audit and Schema Alignment

**Status:** Audit completed from repository source on 2026-12-14  
**Repository baseline:** `main` at `b7d025557f1f997109e8ed096bdd439a52f9d2f4`  
**Related roadmap:** `docs/architecture/PERSONAL_INTELLIGENCE_LAYER.md`  
**Scope:** Static source and migration review. No production database was queried or changed for this audit.

---

## 1. Executive conclusion

**Do not create a second personal-memory subsystem.** The API already contains a substantial Phase 4 executive-memory foundation and Phase 3 semantic retrieval. The right implementation is to consolidate and extend these capabilities into the Personal Intelligence Layer (PIL), with explicit contracts and query orchestration.

The repository already has:
- Owner-scoped entities, aliases, relationships, observations and interaction timeline.
- A decision ledger with revisions, supersession and conflict review.
- A commitment ledger with action events and carry-forward semantics.
- Executive memory and executive insights APIs, including briefing, search, export and delete paths.
- Meeting-level semantic chunks and vector retrieval.
- A durable meeting-intelligence workflow that invokes secondary memory and commitment ingestion after meeting notes are saved.

This is materially more advanced than the initial greenfield logical model. The first delivery should be an **integration and coverage improvement**, not a parallel set of tables.

### Important scope qualification

This is a code/migration audit, not proof that every migration is applied to every environment, that all rows exist in production, or that all paths are enabled in runtime configuration. Environment migration state and runtime feature configuration require separate verification before rollout.

---

## 2. Existing capability inventory

| PIL capability | Existing implementation | Audit finding |
|---|---|---|
| Canonical people/projects/topics/accounts | `memory_entities`, `memory_entity_aliases` | Reuse. Entity types currently include person, account, project and topic. |
| Relationships | `memory_entity_relationships` | Reuse. Owner-scoped endpoints, provenance and validity bounds exist. |
| Meeting observations | `memory_observations` | Reuse. Includes source meeting/transcript, evidence offsets, confidence, model/prompt metadata and review state. |
| Meeting timeline | `interaction_timeline`, `interaction_timeline_entities` | Reuse. One timeline row per owner/meeting, with entity links. |
| Decisions and evolution | `memory_decisions`, `memory_decision_revisions`, decision links/conflicts | Reuse. Revision history and supersession/conflict handling exist. |
| Commitments | `action_items`, `action_item_events` | Reuse. Existing ledger has review state, source key, evidence and lifecycle events. |
| Executive analytics | Executive insights API/repository and briefing paths | Reuse selectively. Existing insight endpoints operate over memory/decision/priority/escalation/commitment records; there is no `public.executive_insights` table in the live inventory. |
| Semantic evidence | `meeting_assistant_chunks` with 768-dimensional embeddings | Reuse for meeting-level retrieval. Do not create a second embedding store until a measured limitation requires it. |
| Extraction idempotency/recovery | `memory_ingestion_runs`, source keys and retry path | Reuse and strengthen. Existing ingestion is retry-aware. |
| Incremental trigger | Meeting-intelligence workflow calls secondary ingestion after notes are saved | Reuse. Trigger is currently based on saved meeting notes, not a standalone transcript-to-PIL pipeline. |
| User export/delete | Executive memory API and repository methods | Reuse but verify complete derived-data coverage and policy alignment. |

### Source files reviewed

- `app/api/executive_memory.py`
- `app/jobs/executive_memory_repository.py`
- `app/api/executive_insights.py`
- `app/jobs/executive_insights_repository.py`
- `app/jobs/commitment_repository.py`
- `app/api/commitments.py`
- `app/api/meeting_assistant.py`
- `app/jobs/meeting_intelligence_workflow_executor.py`
- `app/jobs/library_repository.py`
- `app/schemas/executive_memory.py`
- `docs/identity-and-data-model.md`

Relevant migration families:
- P3 semantic retrieval and retention.
- P4 executive memory foundation, ingestion idempotency/recovery, decision ledger and supersession.
- P4 action-item commitment ledger and event history.
- P5 workflow control plane.
- P7 assistant API-owned inference and metadata query support.

---

## 3. Key architectural finding: the ingestion path already exists

The current meeting-intelligence workflow executor performs secondary ingestion after a successful meeting-notes artifact is available:

1. It loads the meeting under the workflow owner.
2. It calls `ExecutiveMemoryRepository.ingest_meeting_notes(...)`.
3. It calls `CommitmentRepository.ingest_action_items(...)`.
4. Memory ingestion builds observations, timeline summary and decisions from structured meeting notes.
5. It persists observations with an owner/source-key conflict target.
6. It upserts the meeting timeline.
7. It ingests decisions through a database RPC and runs reviewable decision-conflict detection.
8. It records ingestion status and supports retry from the saved source artifact.

This is a valuable existing integration point. Do not add another trigger that independently processes the same meeting without first consolidating idempotency and workflow ownership.

### Current limitation

The pipeline's structured-memory extraction input is the generated meeting-notes payload. It is not yet a general, independently versioned PIL extraction contract over accumulated transcript evidence. The current observation builder and notes schema should be evaluated for coverage and evidence fidelity before expanding the taxonomy.

---

## 4. Gaps against the PIL target

| Gap | Why it matters | Phase 0/1 decision |
|---|---|---|
| No single PIL capability contract | Existing features are spread across executive memory, insights, commitments and assistant retrieval | Define a canonical internal domain contract and map existing stores to it |
| Topic analytics not proven as a durable aggregate | Topic/theme observations exist, but no dedicated time-bucket analytics table was identified in the reviewed migration inventory | First derive counts from observations/timeline with SQL; add aggregates only if query performance requires them |
| Semantic index is meeting-centric | Existing vector chunks are keyed to meeting and chunk index | Keep source-of-truth per-meeting chunks; implement cross-meeting query planning across owner-authorised meeting IDs |
| Extraction trigger is coupled to notes completion | Existing ingestion runs after notes artifact success | Reuse workflow transition initially; decouple only if a concrete use case needs it |
| Provenance granularity is mixed | Observations/decisions carry source meeting/transcript and offsets; timeline is a summary; action evidence has its own model | Standardise response-level evidence references without duplicating source text |
| Entity matching is conservative string matching | Existing code suggests entities using canonical names/aliases found in observation text | Retain as deterministic candidate matching; require review/stronger evidence for ambiguous entity resolution |
| Retention policy needs product alignment | Executive memory API declares a 365-day policy and excludes source meetings/transcripts and commitment ledger | PIL must explicitly decide retention for each derived record type; do not silently inherit or widen retention |
| Deletion coverage needs audit | Memory delete path lists memory tables; commitments have separate export/delete lifecycle | Define a single deletion orchestration contract and verify semantic chunks, assistant answers, aggregates and caches |
| User-level profile projection is not established as canonical | Timeline, observations and entities exist; no verified canonical profile projection was established in this audit | Treat profile summary as a derived/cacheable projection, never the system of record |
| Extraction quality baseline is not established here | Code presence does not prove factual accuracy | Build labelled evaluation set before broad backfill |

---

## 5. Canonical reuse map — do not create parallel tables

The initial roadmap's proposed names should be mapped as follows:

| Initial logical name | Canonical existing store | Action |
|---|---|---|
| `user_intelligence_profiles` | No canonical table established | Defer; derive profile from existing records or introduce a rebuildable projection only after query requirements are clear |
| `user_entities` | `memory_entities` | Reuse |
| entity aliases | `memory_entity_aliases` | Reuse |
| entity relationships | `memory_entity_relationships` | Reuse |
| observations/evidence | `memory_observations` plus source references | Reuse; standardise evidence response contract |
| decisions | `memory_decisions` and `memory_decision_revisions` | Reuse |
| commitments | `action_items` and `action_item_events` | Reuse |
| project intelligence | Project entities + observations + relationships + timeline | Reuse initially; add typed project-state projection only if existing structures cannot answer validated queries |
| topic analytics | Existing observations/timeline and executive-insights capabilities | SQL-derived first; defer new table |
| semantic knowledge chunks | `meeting_assistant_chunks` | Reuse; cross-meeting query planner required |
| extraction jobs | `memory_ingestion_runs` plus durable meeting-intelligence workflow | Reuse initially; verify fields, state transitions and retry guarantees before extension |
| query audit | Existing assistant job/result audit and operational logs | Inspect before introducing another audit table |

**Decision:** no new PIL data tables in Phase 0. Any proposed schema change must show why existing tables cannot satisfy the requirement.

---

## 6. Implementation decisions

1. PIL is a product/domain layer over existing memory, decision, commitment, timeline and semantic retrieval stores.
2. Existing API/Vercel remains the only owner of extraction orchestration and persistence.
3. Local Agent remains inference-only for Whisper/Ollama; it does not read or write Supabase.
4. Existing meeting-intelligence workflow is the initial incremental trigger.
5. SQL is the source for exact counts, time windows, status and aggregate metrics.
6. Existing meeting assistant chunks remain the semantic evidence index for the first iteration.
7. Every query result must preserve owner scope and source meeting provenance.
8. The 365-day executive-memory retention policy is a known existing policy; PIL retention must be explicitly reconciled before adding new derived data.
9. No historical backfill is enabled until extraction quality, retention and cost gates are agreed.
10. No production migration or deployment is part of this Phase 0 audit.

---

## 7. Phase 0 completion checklist

- [x] Inventory existing API, repositories, schemas and migration families.
- [x] Identify existing entity, observation, decision, commitment, timeline and semantic stores.
- [x] Identify existing incremental ingestion trigger and retry path.
- [x] Map initial logical tables to existing canonical stores.
- [x] Record architectural gaps and policy risks.
- [x] Verify production migration state and runtime table inventory (read-only).
- [ ] Inspect complete extraction schema/builders and establish taxonomy coverage.
- [ ] Build labelled evaluation set and baseline extraction metrics.
- [ ] Validate retention/deletion propagation across all derived records.
- [ ] Approve Phase 1 scope and implementation acceptance criteria.

---

## 8. Phase 1 proposal — smallest safe increment

After the remaining Phase 0 checks, Phase 1 should focus on **contract consolidation and evidence correctness**, not a new database subsystem:

1. Define a versioned `PILMeetingExtractionV1` contract that maps into existing observations, decisions, action items, entities and timeline.
2. Add validation that source meeting, transcript and evidence spans belong to the authenticated owner and source meeting.
3. Add explicit extraction provenance/version metadata where existing records do not preserve it.
4. Add an owner-scoped cross-meeting retrieval service that combines SQL over structured records with existing semantic chunk retrieval.
5. Add regression tests for exact counts, cross-meeting evidence, decision evolution, commitment status, no-evidence and cross-owner isolation.
6. Keep the new query path behind a feature flag until acceptance tests pass.

### Explicitly deferred

- New profile table.
- New topic-analytics table.
- New vector table.
- New independent extraction worker.
- Automatic historical backfill.
- Proactive notifications and UI changes.
- Production migration/deployment.

---

## 9. Exit criteria for Phase 0

Phase 0 is complete when:
- The existing schema is mapped to a canonical PIL domain contract.
- The source and evidence guarantees are documented and testable.
- Retention and deletion policies are reconciled.
- Extraction coverage is measured on a labelled sample.
- Phase 1 has a bounded scope with no duplicate source-of-truth tables.

Until those conditions are met, implementation must remain additive, feature-flagged and non-disruptive to current Ask Workspace behaviour.


---

## 10. Production schema and data verification addendum

**Read-only verification performed:** 2026-12-14 against Supabase project `Whisper` (`nxkooahxizfbqgrsnvjd`, Mumbai region, PostgreSQL 17). No writes or migrations were executed.

### Migration state

The production migration ledger includes the P3 semantic retrieval, P4 executive memory/decision/commitment, P5 workflow, P6 location and P7 assistant migrations present in the repository baseline, including the three P7 metadata-query migrations from 2026-12-14.

This verifies the relevant migration versions are recorded in the production database. It does not establish that every runtime path is enabled or that every feature is producing data.

### Live table inventory

The Supabase table inventory reports RLS enabled on each of the following PIL-relevant tables:

| Table | Approximate live row count |
|---|---:|
| `memory_observations` | 161 |
| `memory_decisions` | 32 |
| `memory_decision_revisions` | 32 |
| `memory_ingestion_runs` | 26 |
| `interaction_timeline` | 20 |
| `memory_entities` | 0 |
| `memory_entity_aliases` | 0 |
| `memory_entity_relationships` | 0 |
| `interaction_timeline_entities` | 0 |
| `action_items` | 37 |
| `action_item_events` | 37 |
| `meeting_assistant_chunks` | 0 |
| `meeting_intelligence_versions` | 24 |
| `meeting_intelligence_workflows` | 28 |

Counts are table-level totals returned by schema introspection, not a user-facing analytics report.

### Read-only grouped status check

- Memory ingestion runs: 26 succeeded.
- Memory observations: 161 suggested; no confirmed/corrected/rejected observations in the grouped result.
- Observation types: 60 key points, 37 commitment candidates, 32 decisions, 32 open questions.
- Decision ledger: 32 proposed decisions.
- Commitment ledger: 37 open, suggested action items.
- Semantic assistant chunks: no rows were returned by the grouped model query; the table inventory also reported zero rows.

### Interpretation and implementation impact

1. **Extraction is running and persisting structured candidate intelligence.** The 26 successful ingestion runs and 161 observations prove the existing notes-driven path is active in this database.
2. **Review/confirmation is a significant product gap.** All observed memory items and action items are still suggested; current counts do not show a confirmed user-validated layer. PIL should preserve the distinction between candidate extraction and accepted facts.
3. **Entity resolution is not materially populated yet.** Entity, alias, relationship and timeline-entity-link tables currently report zero rows despite observations existing. The current name-matching helper is not resulting in a populated entity graph in this dataset. Investigate why before building more entity features.
4. **Semantic retrieval needs a separate production-readiness investigation.** The vector table reports zero chunks, despite the schema and retrieval RPC existing. Do not assume cross-meeting RAG is operational just because the migration is present.
5. **Do not add new analytics tables yet.** First establish whether observations, decisions, commitments and meeting metadata can answer the pilot questions through owner-scoped SQL, and resolve the semantic indexing gap.

### Correction to capability inventory

There is no `public.executive_insights` table in the live table inventory. Executive insights APIs/repositories operate over existing memory/decision/priority/escalation/commitment data. Treat "executive insights" as an application capability, not a canonical table.

### New Phase 0 follow-up priorities

- [ ] Trace why `memory_entities` and relationship/link tables remain empty; identify expected entity creation path and failure/skip behaviour.
- [ ] Trace the semantic chunk generation/indexing workflow and determine why `meeting_assistant_chunks` is empty.
- [ ] Define a user review/confirmation journey for suggested observations, decisions and commitments; do not silently promote candidates to confirmed facts.
- [ ] Verify retention and deletion functions against actual dependent tables and vector data.
- [ ] Add production-readiness checks for extraction completeness and semantic index freshness before enabling PIL cross-meeting answers.
