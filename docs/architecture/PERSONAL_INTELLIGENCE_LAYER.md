# Personal Intelligence Layer (PIL)
## Product vision, architecture, data model and implementation roadmap

**Status:** Proposed — architecture and delivery baseline  
**Owner:** Meeting Intelligence  
**Target repository:** `meeting-intelligence-api`  
**Last updated:** 2026-12-14

---

## 1. Executive summary

Meeting Intelligence (MI) should evolve from meeting-centric capture and retrieval into a **Personal Work Intelligence System**.

The Personal Intelligence Layer (PIL) is the persistent, user-scoped intelligence capability that accumulates evidence from a user's meetings and makes it useful across time. It should understand not only what was said in an individual meeting, but also what happened, what is changing, what remains unresolved, and what may need attention.

PIL is an extension of Meeting Intelligence, not a separate product or inference service. It will use the existing API/Vercel and Supabase architecture, preserve the established Local Agent boundary, and augment — not destabilise — the current Ask Workspace experience.

### Product promise

> It remembers what you discussed, understands what you are working on, tracks what changes, and helps you decide what needs attention.

### Core design decision

Do not implement this as embeddings-only RAG. Maintain two complementary forms of persistent intelligence:

1. **Structured intelligence:** queryable facts, entities, decisions, commitments, projects, metrics and time-series aggregates in PostgreSQL.
2. **Semantic intelligence:** evidence-bearing transcript passages and extracted knowledge chunks indexed for semantic retrieval.

A query orchestrator combines SQL, semantic retrieval and relationship traversal, then uses model reasoning to produce a grounded answer.

---

## 2. Product goals and non-goals

### Goals

- Build an evolving, user-scoped understanding across accumulated meetings.
- Answer questions that span one meeting, many meetings, projects and time periods.
- Track decisions, commitments, risks, topics, people and project context over time.
- Make every material insight traceable to source meetings and transcript evidence.
- Support exact analytics and open-ended questions through one coherent Ask Workspace experience.
- Incrementally process new meetings and backfill historical meetings.
- Detect changes, contradictions, unresolved items and emerging patterns.
- Keep extraction, retrieval, persistence and workflow orchestration in the API.

### Non-goals for the initial release

- Replacing the transcript, meeting notes or existing per-meeting intelligence models.
- Building a general-purpose enterprise knowledge graph platform.
- Automatically updating external project-management or CRM systems.
- Treating inferred user attributes, sentiment or personality labels as facts.
- Introducing a new database, vector service or independent inference gateway.
- Making proactive notifications a prerequisite for the first usable release.

---

## 3. Market and competitor benchmark

This is a public-capability benchmark, not a hands-on product test or a claim about competitors' internal architecture. Public product pages do not establish whether a vendor uses a relational facts store, graph database, vector database or a combination.

| Competitor | Publicly documented overlap | Implication for MI |
|---|---|---|
| Fireflies.ai / AskFred | Search and question-answering across meeting history; meeting intelligence and a second-brain/knowledge-base positioning | Cross-meeting Q&A and searchable meeting memory are table stakes |
| Granola | Search and synthesis across meeting notes, meeting memory and context for future conversations | Personal context and pre-meeting continuity are important user experiences |
| Fathom | Cross-meeting search and topic tracking / trackers | Recurring themes and evidence-backed tracking should be supported |
| Otter.ai | AI chat over conversations and connected workspace context | Natural-language querying across accumulated conversations is expected |
| Avoma | Conversation intelligence, recurring topics, coaching and revenue-oriented analytics | Structured longitudinal analytics can be valuable, particularly for teams and business workflows |

### Competitive conclusion

The existence of meeting search, cross-meeting Q&A, summaries, topic tracking and action extraction is not a differentiator by itself.

MI should differentiate through the depth and reliability of its persistent intelligence:

1. **Fact evolution:** represent how a decision, commitment or project state changes, rather than storing disconnected summaries.
2. **Personal work profile:** connect projects, priorities, responsibilities, stakeholders and commitments across meetings.
3. **Evidence-first intelligence:** every claim has provenance, timestamps, confidence and a route back to source evidence.
4. **Longitudinal analytics:** answer questions about trends, recurring blockers, decision velocity and unresolved commitments over time.
5. **Proactive intelligence:** surface emerging risks and changes when confidence and evidence justify it.
6. **User control:** make retention, correction, exclusion and deletion understandable and enforceable.

The product should not claim that persistent memory is unique. The opportunity is to deliver a more structured, explainable and user-controlled implementation.

### Public references

- Fireflies: https://fireflies.ai/
- Fireflies AskFred: https://fireflies.ai/product/askfred
- Granola: https://www.granola.ai/
- Fathom: https://fathom.video/
- Fathom trackers: https://help.fathom.video/
- Otter: https://otter.ai/
- Avoma: https://www.avoma.com/

Revalidate competitor features during product reviews; public packaging and availability change.

---

## 4. User-facing intelligence model

MI should progressively distinguish four layers:

| Layer | Meaning | Example question |
|---|---|---|
| What was said | Source transcript and direct evidence | "What did we say about the launch date?" |
| What happened | Extracted events, decisions, commitments and status changes | "What did we decide in the last review?" |
| What is emerging | Patterns across meetings and time | "Which blockers keep recurring?" |
| What it means | Evidence-backed synthesis and recommendations | "What needs my attention this week?" |

### Initial intelligence dimensions

1. **Topics and interests:** recurring subjects, technologies, business areas and their evolution.
2. **People and relationships:** people mentioned, stated roles, organisations, projects and interaction history.
3. **Decisions:** decision, rationale, alternatives where stated, owner, effective date and later changes.
4. **Actions and commitments:** action, accountable person, due date, status, completion evidence and source.
5. **Project intelligence:** initiatives, milestones, status, risks, dependencies and stakeholders.
6. **Trends and patterns:** topic frequency, recurring blockers, changing priorities and unresolved themes.

Do not infer a relationship, commitment, decision or identity from weak evidence. Preserve whether a value was explicitly stated, extracted with high confidence, or inferred.

---

## 5. Reference architecture

```mermaid
flowchart TD
  A[Completed meeting and transcript] --> B[API-owned extraction workflow]
  B --> C[Evidence and entity resolution]
  C --> D[Structured intelligence store]
  C --> E[Semantic knowledge store]
  D --> F[Analytics and temporal queries]
  E --> G[Semantic retrieval]
  F --> H[Ask Workspace query orchestrator]
  G --> H
  H --> I[Evidence synthesis and answer]
  I --> J[Answer with meeting citations]
  B --> K[Extraction job status and retries]
```

### Responsibilities

**API / Vercel**
- Own extraction workflow scheduling, job state, retries and idempotency.
- Retrieve authorised meeting and transcript context.
- Build extraction and synthesis prompts.
- Validate model output against schemas and evidence constraints.
- Resolve entities and persist structured facts and semantic chunks.
- Run SQL analytics, hybrid retrieval and query orchestration.
- Enforce tenant/user ownership and retention/deletion policies.
- Return answers with citations to source meetings and transcript ranges.

**Supabase / PostgreSQL**
- Store structured intelligence, provenance, job state and queryable aggregates.
- Store embeddings using the existing supported PostgreSQL/vector capability where available.
- Enforce owner scoping with database constraints and Row Level Security as appropriate.
- Provide transactional persistence and indexed retrieval.

**Local Agent**
- Remains an inference executor only for Whisper and Ollama.
- Receives API-authored inference jobs through the existing authenticated broker.
- Does not query Supabase, retrieve meetings, orchestrate extraction, resolve entities or persist intelligence.
- No new Local Agent business logic is introduced for PIL.

**Clients (Web, Android and iOS)**
- Continue to use API contracts.
- Present cross-meeting answers, source evidence and future intelligence views consistently.
- Do not access intelligence tables directly.

### Processing flow

1. A meeting transcript reaches its existing completed/eligible state.
2. API creates an idempotent intelligence extraction job.
3. API gathers bounded transcript and meeting metadata.
4. Extraction identifies candidate facts, entities, topics and evidence spans.
5. API validates schema, ownership, source references and confidence.
6. API resolves entities within the same user's workspace.
7. API upserts structured records and semantic chunks.
8. API updates derived aggregates and marks the extraction version complete.
9. Ask Workspace can retrieve the new intelligence.
10. Reprocessing updates or supersedes prior extracted records without duplicating them.

---

## 6. Data model proposal

The following is a logical model, not yet a migration specification. Exact column types, existing table reuse, indexes, RLS policies and migration ordering must be validated against the current production schema before implementation.

All user-owned records must carry an explicit owner/workspace scope. Meeting and transcript references must be checked against that scope.

| Logical table | Purpose | Key attributes |
|---|---|---|
| `user_intelligence_profiles` | Current compact profile and processing watermark | owner, profile summary, schema version, last processed time |
| `user_entities` | Canonical people, organisations, projects and topics | owner, entity type, canonical name, aliases, attributes |
| `user_entity_mentions` | Evidence that an entity appeared in a source | entity, meeting, transcript span, mention text |
| `user_decisions` | Decisions and their lifecycle | description, rationale, status, effective time, supersedes |
| `user_commitments` | Actions and promises | description, owner entity/person, due date, status, completion evidence |
| `user_project_intelligence` | Project status, milestones, risks and dependencies | project entity, status, risk, valid time |
| `user_topic_analytics` | Topic counts and time-bucket aggregates | topic entity, period, count, duration if reliable |
| `user_knowledge_chunks` | Semantic chunks with embeddings | content, embedding, source meeting, source span, metadata |
| `user_intelligence_evidence` | Provenance linking facts to one or more sources | record type/id, meeting, transcript span, evidence quote/hash |
| `intelligence_extraction_jobs` | Durable extraction workflow state | owner, meeting, state, attempts, extractor version, lease |
| `intelligence_query_audit` | Optional operational/audit record for query diagnostics | owner, query class, retrieval references, model/version, timing |

### Data modelling principles

- Reuse existing canonical meeting, transcript, speaker and user identity tables where they already satisfy the requirement. Avoid parallel copies of source-of-truth data.
- Keep evidence/provenance first-class; do not store a fact without a source or an explicit system-generated derivation.
- Use stable IDs and explicit entity types. Do not rely on display names as identity.
- Model time explicitly: distinguish when something was said, when it became true, when the system learned it, and when it was superseded.
- Keep current state and historical state distinguishable.
- Treat confidence as calibrated metadata, not a guarantee of correctness.
- Store only the minimum necessary transcript-derived content; prefer source references and bounded evidence snippets over duplicating full transcripts.
- Support corrections, user feedback and deletion propagation.
- Use a schema/extractor version so historical records can be safely reprocessed.

### Temporal fields

Where applicable, distinguish:
- `source_occurred_at`: time of the meeting event or statement.
- `valid_from` / `valid_to`: interval during which a fact is believed to be true.
- `observed_at`: when the extraction pipeline recorded it.
- `superseded_by`: replacement fact, when applicable.

This prevents a later update from erasing the history of what was previously decided.

---

## 7. Extraction contract

Extraction should return typed, bounded, evidence-bearing objects. It must not return free-form profile prose as the only durable output.

### Candidate output envelope

```json
{
  "schema_version": "pil-extraction.v1",
  "extractor_version": "string",
  "meeting_id": "uuid",
  "owner_id": "uuid",
  "entities": [],
  "topics": [],
  "decisions": [],
  "commitments": [],
  "project_updates": [],
  "risks": [],
  "knowledge_chunks": [],
  "warnings": []
}
```

Each extracted item should include:
- A stable item type and extraction identifier.
- Normalised content and relevant attributes.
- Evidence references: meeting ID, transcript segment IDs or offsets, speaker ID where available.
- Evidence quote or bounded excerpt sufficient for validation.
- Confidence and extraction method.
- Explicit/inferred classification.
- Temporal information where meaningful.
- Entity references resolved only within the owner's scope.

### Validation rules

- Reject evidence references outside the source meeting or owner's scope.
- Reject unsupported speaker identity claims. Diarization speaker labels are not verified real-world identities.
- Do not convert tentative language into a confirmed commitment or decision.
- Do not invent due dates, owners, project associations or causal explanations.
- Preserve uncertainty and conflicting statements.
- Require stronger evidence for state transitions than for candidate topic extraction.
- Enforce output-size and item-count limits.
- Validate with typed schemas before persistence.

---

## 8. Hybrid retrieval and query execution

Use a query planner rather than sending every question directly to vector search.

| Query class | Primary retrieval | Secondary retrieval |
|---|---|---|
| Exact count / date / frequency | SQL | None or evidence samples |
| Commitments and overdue actions | SQL over structured records | Source transcript passages |
| Recurring themes / blockers | Aggregates and SQL | Semantic retrieval for supporting examples |
| Historical discussion | Semantic retrieval | Meeting metadata and timeline |
| Decision evolution | Temporal structured query | Evidence from each decision/change |
| Project status | Project and event records | Recent supporting discussions |
| Open-ended synthesis | Hybrid SQL + RAG | Entity relationships and timeline |

### Answer pipeline

1. Classify intent and time scope.
2. Identify relevant owner-scoped entities and filters.
3. Execute bounded SQL queries for exact facts and metrics.
4. Retrieve semantically relevant passages for context.
5. Join results through verified meeting/entity references.
6. Synthesize only what the evidence supports.
7. Return a concise answer with source meetings, dates and transcript evidence.
8. State when evidence is insufficient or contradictory.

### Citation requirements

- Distinguish structured facts from direct transcript quotations and model-generated synthesis.
- Every material factual claim should link to at least one source meeting.
- Where possible, include transcript segment/time references.
- Aggregate metrics should disclose the time window and denominator.
- Do not imply that absence from retrieved evidence proves an event never happened.

---

## 9. Analytics catalogue

Initial metrics should be simple, explainable and reproducible.

| Metric | Definition / caveat |
|---|---|
| Topic frequency | Meetings containing a topic in a selected time window; deduplicate repeated mentions within a meeting |
| Topic share | Topic-associated meeting duration / eligible meeting duration; only calculate when duration attribution is reliable |
| Commitment closure rate | Commitments marked completed / commitments due or created in the defined cohort; state cohort definition |
| Overdue commitments | Open commitments whose due date is before the query date |
| Decision throughput | Count of evidence-backed decisions per period |
| Decision reversal / change rate | Decisions superseded or materially changed / decisions in the cohort |
| Recurring blocker rate | Distinct meetings containing the same resolved blocker category in a period |
| Project risk trend | Change in explicitly extracted risk status over time |
| Follow-through latency | Time from commitment creation to evidence-backed completion |

Do not expose precision that the source data cannot support. For example, topic duration should not be inferred from mention count alone.

---

## 10. Historical backfill and incremental processing

### Incremental path

- Trigger after transcript completion and eligibility checks.
- Use a unique idempotency key based on owner, meeting and extraction version.
- Process bounded transcript windows/chunks.
- Persist results transactionally where feasible.
- Retry transient failures with bounded backoff.
- Record terminal failures and make them reprocessable.
- Ensure a duplicate event cannot create duplicate facts or chunks.

### Backfill path

- Start with a small owner-scoped pilot cohort.
- Process meetings in bounded batches with rate and cost controls.
- Track per-meeting progress, extraction version and failure reason.
- Allow pause/resume and safe retry.
- Prioritise recent meetings for initial user value, then expand historically.
- Do not make Ask Workspace wait for the backfill.
- Compare extraction quality on a labelled sample before broad rollout.

### Reprocessing

When the extraction schema or model changes:
- Create a new extractor version.
- Reprocess into a staged/versioned result set.
- Compare old and new facts and evidence.
- Promote validated results and supersede prior versions.
- Preserve user corrections and exclusions.
- Avoid destructive replacement without an auditable migration plan.

---

## 11. Privacy, security and user control

- Enforce owner/workspace isolation at API and database layers.
- Never trust client-supplied owner IDs without deriving and validating authenticated identity.
- Apply RLS and least-privilege database grants to new tables and RPCs.
- Do not expose service-role credentials to clients or Local Agent.
- Keep intelligence data subject to source-meeting access and deletion policies.
- Provide a path to exclude a meeting from intelligence extraction.
- Propagate meeting deletion and user deletion to derived facts, embeddings, aggregates and cached profiles.
- Support correction/feedback for wrong entities, decisions and commitments.
- Define retention separately for transcripts, evidence snippets, extracted facts and operational logs.
- Treat sensitive or high-impact inferences conservatively; do not infer protected traits or private attributes.
- Make profile summaries derived and regenerable, not the sole source of truth.

---

## 12. Operational design and cost controls

- Reuse existing model routing and Local Agent inference broker.
- Batch extraction where it improves throughput without weakening evidence alignment.
- Use deterministic SQL for counts and metrics; do not spend inference tokens answering database questions.
- Use embeddings for semantic retrieval, not as a substitute for structured facts.
- Cache only derived, versioned results with clear invalidation rules.
- Bound transcript context, output tokens, retries and per-meeting extraction size.
- Record token usage, model, duration, retries and failure categories.
- Prefer installed/local Ollama inference where appropriate, subject to capacity and quality gates.
- Do not introduce paid external model dependencies by default; preserve explicit model configuration and no silent cloud fallback.
- Measure cost and latency per meeting and per query before enabling broad backfill.

---

## 13. Delivery roadmap

### Phase 0 — Discovery and schema alignment
- [ ] Inventory existing meeting, transcript, assistant, action, entity and embedding tables.
- [ ] Identify reusable tables and existing RLS/grant conventions.
- [ ] Define the first extraction taxonomy and typed contract.
- [ ] Select one pilot user/workspace and a bounded meeting sample.
- [ ] Establish labelled quality dataset and baseline metrics.
- [ ] Finalise logical-to-physical schema and migration plan.

**Exit criteria:** reviewed schema, threat/privacy review, extraction contract and measurable pilot acceptance criteria.

### Phase 1 — Durable intelligence foundation
- [ ] Add versioned extraction job model and idempotency.
- [ ] Add provenance/evidence model.
- [ ] Add the minimum structured entities, decisions and commitments tables or safe extensions to existing tables.
- [ ] Add semantic knowledge chunk storage using existing vector capability.
- [ ] Add owner isolation, RLS, grants, indexes and deletion handling.
- [ ] Add repository and service tests.

**Exit criteria:** secure owner-scoped persistence with repeatable tests and no regression to current meeting/assistant workflows.

### Phase 2 — Incremental extraction
- [ ] Trigger extraction after eligible transcript completion.
- [ ] Implement schema-validated extraction and evidence checks.
- [ ] Resolve entities within an owner scope.
- [ ] Persist topics, decisions, commitments and project updates.
- [ ] Add retry, lease, idempotency and reprocessing controls.
- [ ] Add operational status and failure diagnostics.

**Exit criteria:** new meetings populate intelligence reliably; repeated processing creates no duplicate active facts.

### Phase 3 — Ask Workspace hybrid retrieval
- [ ] Add query intent classification and query planning.
- [ ] Implement SQL analytics for counts, topics, commitments and trends.
- [ ] Implement semantic retrieval over evidence-bearing chunks.
- [ ] Join structured records and source evidence.
- [ ] Return source meeting and transcript citations.
- [ ] Add tests for exact, semantic, temporal, contradictory and no-evidence questions.

**Exit criteria:** supported cross-meeting questions return accurate, evidence-grounded answers; existing Ask Workspace behaviours remain intact.

### Phase 4 — Historical backfill and longitudinal analytics
- [ ] Build resumable, bounded backfill.
- [ ] Pilot on a limited historical cohort.
- [ ] Evaluate extraction precision/recall on labelled examples.
- [ ] Add trend metrics and decision/commitment evolution.
- [ ] Expand backfill only after quality and cost gates pass.

**Exit criteria:** historical intelligence is complete for the pilot cohort, quality is measured, and cost/latency are within agreed limits.

### Phase 5 — Personal intelligence experience
- [ ] Add a personal intelligence overview.
- [ ] Surface recurring topics, open commitments and project changes.
- [ ] Add evidence drill-down and correction controls.
- [ ] Add proactive insights behind user controls.
- [ ] Ensure Web, Android and iOS parity.

**Exit criteria:** users can inspect, question, correct and act on their accumulated intelligence across supported clients.

---

## 14. Acceptance criteria and quality gates

### Correctness
- Exact counts and date-window queries are SQL-backed.
- Every surfaced decision/commitment has source evidence.
- Conflicting or superseded facts are represented rather than silently overwritten.
- No unsupported owner, speaker identity, deadline or status is invented.
- Retrieval respects the requested time range and owner scope.

### Security
- Cross-owner reads/writes fail in API and database tests.
- RLS and grants are verified for every new table/RPC.
- Deletion removes or invalidates derived intelligence according to policy.
- Local Agent has no direct database access.

### Reliability
- Extraction is idempotent and resumable.
- Transient inference failures do not lose the extraction job.
- Backfill can pause and resume safely.
- Ask Workspace remains usable when extraction is delayed or unavailable.

### Quality metrics to establish in Phase 0
- Precision of extracted decisions and commitments.
- Recall of actionable commitments on labelled meetings.
- Entity resolution accuracy.
- Citation correctness and evidence coverage.
- Answer accuracy for a fixed cross-meeting evaluation set.
- Duplicate/contradiction rate after reprocessing.
- Extraction latency and cost per meeting.
- Query latency by query class.

Do not set arbitrary numeric release thresholds until the baseline dataset and measurement method are agreed in Phase 0.

---

## 15. Initial pilot questions

The first pilot should prove the following end-to-end:

1. "Which topics have appeared most often in my meetings this month?"
2. "What commitments have I made that are still open?"
3. "Which decisions changed after they were first made?"
4. "What are the recurring blockers across my projects?"
5. "What changed in Project X over the last six weeks?"
6. "Who are the key stakeholders repeatedly involved in Project X?"
7. "Summarise the evolution of this topic across my last ten meetings."

Each answer must include its time window, relevant evidence and source meetings. If the underlying evidence is incomplete, MI must say so.

---

## 16. Rollout principles

1. Protect the current Ask Workspace path; introduce PIL behind a feature flag.
2. Start with a narrow taxonomy and a small pilot rather than extracting everything.
3. Prefer high-confidence, directly evidenced facts before inferred patterns.
4. Use SQL for deterministic analytics and RAG for contextual evidence.
5. Keep every extracted item traceable, correctable and deletable.
6. Measure quality before scaling historical backfill.
7. Keep the API as the sole owner of business logic and persistence.
8. Do not deploy automatically as part of documentation or implementation changes.

---

## 17. Immediate next actions

1. Audit the current MI schema and code for existing reusable action, entity, embedding, assistant and transcript structures.
2. Map this logical model onto the existing schema; avoid creating duplicate concepts.
3. Produce a concrete Phase 0 schema and extraction-contract proposal.
4. Build a labelled evaluation set from a small, authorised sample of meetings.
5. Implement the minimum viable extraction foundation behind a feature flag.
6. Keep the current Ask Workspace retest and production stability work independent of this initiative.

**This document is the working product and architecture baseline.** Update it as implementation decisions are validated; do not treat proposed tables or unchecked roadmap items as implemented.
