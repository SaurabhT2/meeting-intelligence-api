# Ask Your Meetings — Current Implementation Architecture

**Status:** As implemented on `main`  
**Repository:** `SaurabhT2/meeting-intelligence-api`  
**Snapshot date:** 2026-12-15  
**Scope:** Current Ask request orchestration, intent planning, retrieval, evidence fusion, answer generation, and response composition.

> This document describes the implementation present on `main`. It is an architecture baseline, not a target-state proposal. It intentionally distinguishes implemented behaviour from limitations and areas requiring further verification.

## 1. Executive summary

Ask Your Meetings is an asynchronous, API-orchestrated, evidence-grounded question-answering workflow. It accepts a natural-language question and either a selected-meeting scope or the user's full meeting library.

The API first performs deterministic intent recognition and metadata/commitment handling where possible. Requests that need semantic understanding are sent through the Local Agent inference queue for LLM-assisted intent and scope planning. Each semantic intent is embedded independently. The API then retrieves evidence from semantic transcript chunks, lexical meeting/transcript search, and executive memory/commitment records, applying the intent's resolved meeting boundary to each retrieval path.

Evidence is fused and bounded, then sent to a separate LLM answer-generation stage. The answer parser validates citation IDs, meeting linkage, and quoted text against the evidence supplied to the model. Deterministic results and semantic answers are composed by intent so one unavailable intent need not erase successful results for other intents.

The principal orchestration is implemented in:

- `app/api/assistant_jobs.py`
- `app/services/ask_intent_planner.py`
- `app/services/ask_semantic_planner.py`
- `app/services/meeting_qa.py`
- `app/services/meeting_query_intents.py`
- `app/jobs/assistant_job_repository.py`
- `app/jobs/local_inference_repository.py`
- `app/jobs/library_repository.py`
- `app/jobs/executive_memory_repository.py`
- `app/jobs/commitment_repository.py`

## 2. System context and components

```mermaid
flowchart LR
    UI[Web / mobile Ask UI] --> API[Meeting Intelligence API]
    API --> AUTH[Authentication and feature gate]
    API --> JOBS[(Assistant job store)]
    API --> LIB[(Meeting library metadata)]
    API --> COM[(Commitment store)]
    API --> INFQ[(Local inference job queue)]
    INFQ --> AGENT[Local Agent / inference runtime]
    AGENT --> MODELS[Chat and embedding models]
    API --> VEC[(Semantic transcript chunks)]
    API --> MEM[(Executive memory)]
    API --> TRANS[(Meeting and transcript records)]
    API --> FUSE[Evidence fusion]
    FUSE --> QA[Grounded answer generation]
    QA --> AGENT
    API --> RESULT[Validated answer and citations]
    RESULT --> UI
```

### Responsibilities

| Component | Responsibility |
|---|---|
| Web/mobile client | Submits the question and optional meeting ID(s), then polls the assistant job. The API contract is asynchronous. |
| Assistant API | Authenticates the owner, validates scope, creates and advances workflow checkpoints, performs retrieval, validates results, and returns the public job representation. |
| Assistant job repository | Persists Ask job status and workflow checkpoint state, including the current inference job ID and stage. |
| Library repository | Provides owner-scoped meeting metadata, owner timezone, date-window meeting lookup, and lexical meeting search. |
| Local inference repository / Local Agent | Queues chat-completion and embedding operations and exposes their status/results to the API. |
| Semantic index | Supplies vector-searchable transcript chunks, scoped by owner and optionally meeting IDs. |
| Executive memory repository | Retrieves owner-scoped entities, aliases, observations, decisions, timeline entries, and relationships. |
| Commitment repository | Retrieves open, overdue, and query-matched commitments/action items. |
| Meeting QA service | Builds bounded evidence prompts and validates model-generated answers and citations. |

The API is the workflow orchestrator. The Local Agent performs inference; it does not own meeting scope, evidence retrieval, or final citation authorization.

## 3. Request contract and scope selection

The request schema is `MeetingAssistantJobRequest`:

- `question`: required, 3–4000 characters.
- `meeting_id`: optional single meeting UUID.
- `meeting_ids`: optional list of 1–20 meeting UUIDs.
- `model`: optional model override, accepted only when it matches the configured meeting-notes model.

The API requires the `meeting_assistant` feature and an authenticated account. Selected meeting IDs are validated against the authenticated owner before processing.

Scope is selected as follows:

- No `meeting_id` and no `meeting_ids`: full-library mode.
- A single `meeting_id`: selected-meeting mode with one meeting.
- `meeting_ids`: selected-meeting mode with the supplied set.

The selected-meeting set is an outer security and relevance boundary. A date scope inside a selected-meeting request can narrow that set but must not expand it.

The public job response deliberately hides internal prompts, evidence, and workflow checkpoints while inference is pending. It exposes the result only after the job reaches `succeeded`.

## 4. Intent planning

Ask currently has two complementary planning mechanisms.

### 4.1 Deterministic intent recognition

`plan_ask_intents()` in `ask_intent_planner.py` recognizes known terms and phrases, including:

- Meeting count and meeting list
- Decisions
- Open to-dos and overdue to-dos
- Follow-ups
- Summaries
- Participants
- Risks and blockers
- Insights and trends
- Duration
- Topics discussed

It splits the request into clauses using punctuation and conjunctions, then recognizes supported categories. The deterministic planner emits at most one instance per recognized category in a request. If it recognizes nothing, it creates a `general_question` semantic intent.

Execution classification:

| Intent category | Execution path |
|---|---|
| `meeting_count` | Deterministic meeting metadata |
| `open_todos`, `overdue_todos` | Deterministic commitment repository |
| Other recognized categories | Grounded semantic retrieval |

The deterministic fast path is used only when all recognized intents are non-semantic and the request is considered fully covered by deterministic patterns. Otherwise the workflow uses semantic planning.

### 4.2 LLM-assisted intent and scope planning

For semantic requests, the API queues a JSON-only chat-completion request through the Local Agent using the configured meeting-notes model. The current request is temperature 0 and asks the planner to classify and decompose the entire question; it must not answer the question or retrieve facts.

The planner catalog includes the categories above plus `general_question`. It returns:

- An ordered list of intent instances.
- A unique ID for each instance (for example, `intent_1`).
- An intent type from the supported catalog.
- A standalone query for that intent.
- A scope for that intent.
- An overall scope and optional clarification strings.

The parser validates supported intent types, unique IDs, non-empty queries, scope kinds, relative-day values, and ISO calendar dates. It rejects empty/invalid plans and reversed date ranges. It preserves repeated intent types when they have distinct instance IDs; therefore the semantic planner is not limited to two intents and can represent multiple instances of the same type.

Supported scope kinds:

- `all_time`
- `relative_day`
- `date_range`
- `selected_meetings`
- `unspecified`

Supported relative-day values are `today`, `yesterday`, `this_week`, `last_week`, `this_month`, and `last_month`.

**Important distinction:** deterministic intent recognition is a lightweight classifier and has a narrower clause/category model. The LLM planner is the primary decomposition path for paraphrases, mixed requests, and requests whose full intent set is not deterministically covered.

## 5. Asynchronous workflow and state transitions

Ask is executed as a persisted job. The client submits once and polls `GET /api/v1/assistant/jobs/{job_id}`. Polling advances the workflow when the associated inference job has completed.

```mermaid
stateDiagram-v2
    [*] --> RequestAccepted
    RequestAccepted --> DeterministicComplete: Fully covered deterministic request
    RequestAccepted --> IntentPlanning: Semantic or mixed request
    IntentPlanning --> QueryEmbedding: Valid intent plan
    IntentPlanning --> PartialComplete: Planner failure / malformed output
    QueryEmbedding --> AnswerGeneration: Evidence retrieved and bounded
    QueryEmbedding --> PartialComplete: No evidence / retrieval failure
    AnswerGeneration --> Complete: Validated answer
    AnswerGeneration --> PartialComplete: Invalid response / inference failure
    DeterministicComplete --> [*]
    Complete --> [*]
    PartialComplete --> [*]
```

### Workflow stages

1. **Request acceptance**
   - Authenticate owner and enforce feature access.
   - Validate selected meetings.
   - Run deterministic intent recognition.
   - Resolve supported deterministic meeting-count requests where applicable.
   - Retrieve deterministic open/overdue commitments when requested.
   - Create an assistant job and checkpoint if semantic inference is needed.

2. **Intent planning**
   - Queue `chat_completions` with idempotency key `meeting-assistant:{job_id}:intent-planning` and priority 75.
   - Persist workflow state with stage `intent_planning`, original question, deterministic results, meeting IDs, scope mode, and configured models.
   - On poll, parse and validate the planner response.

3. **Deterministic intent resolution**
   - Resolve each planned meeting-count intent from meeting metadata.
   - Resolve relative-day and date-range count windows using the owner's timezone.
   - Resolve open/overdue commitment intents from the commitment repository.
   - Keep deterministic results keyed by intent ID for later composition.

4. **Query embedding**
   - Build one embedding input per semantic intent query.
   - Queue the embedding operation through the Local Agent.
   - Validate the embedding response against the expected intent count and 768-dimensional vector size.
   - Persist stage `query_embedding` while retrieval is performed during job polling.

5. **Evidence retrieval and fusion**
   - Resolve each semantic intent's allowed meeting IDs.
   - Run semantic, lexical, and memory retrieval for that intent.
   - Fuse and bound evidence, retaining the evidence-ID allowlist per intent.

6. **Answer generation**
   - Build a grounded JSON chat-completion request with the original question, intent plan, per-intent evidence allowlists, and bounded evidence.
   - Queue `chat_completions` with idempotency key `meeting-assistant:{job_id}:answer` and priority 60.
   - Persist stage `answer_generation`, evidence, retrieval counts, retrieval mode, and intent/evidence mapping.

7. **Validation and composition**
   - Parse the answer response.
   - Validate each citation against the supplied evidence and the evidence assigned to that intent.
   - Compose semantic and deterministic fragments by intent ID.
   - Complete the assistant job and expose the public result.

The job repository's checkpointing allows the workflow to resume across API polling requests without keeping a single HTTP request open for the entire inference lifecycle.

## 6. Per-intent scope resolution and enforcement

The current implementation uses `_meeting_ids_for_intent_scope()` in `assistant_jobs.py`.

For `relative_day` and `date_range` scopes, it:

1. Obtains the owner's timezone from the library repository.
2. Converts the requested period into timezone-aware start and exclusive end datetimes.
3. Queries meeting metadata for the period.
4. Returns the matching meeting IDs.
5. If the original request was selected-meeting mode, intersects the date result with the selected IDs.

For a full-library request:

- `all_time` and `unspecified` return an unbounded meeting-ID filter (`None`).
- A relative-day or explicit date-range scope returns only meetings in that period.

For selected-meeting mode:

- The selected IDs remain the boundary for `all_time`, `unspecified`, and selected-meeting scope.
- A relative-day or date-range scope narrows the selected IDs to the intersection.
- A selected-meeting scope never expands into the full library.

The resolved per-intent IDs are applied to:

- Semantic chunk retrieval (`search_chunks`).
- Lexical retrieval: full-library lexical matches are filtered to permitted IDs; selected-mode lexical lookup starts from the selected/permitted IDs.
- Meeting-linked executive-memory evidence: records without an allowed meeting association are excluded when the intent is bounded to meeting IDs.

This enforcement is significant: a request containing multiple intents with different date scopes can retrieve different meeting sets per intent. The outer selected-meeting boundary remains in force even if an intent's date range includes meetings outside the selection.

## 7. Retrieval architecture

Retrieval is performed independently for each semantic intent. The standalone intent query, rather than only the original compound question, drives embedding and lexical/memory lookup.

### 7.1 Semantic retrieval

- Each semantic intent query is embedded independently.
- The API validates the returned vectors.
- The semantic repository searches transcript chunks for the authenticated owner using the intent vector and resolved meeting-ID filter.
- Results are normalized into evidence records with meeting ID, title, timestamps, source type, source record ID, and text.
- The API applies a second permitted-meeting check to returned rows before accepting them.

### 7.2 Lexical retrieval

- In full-library mode, the library repository searches meeting records using the intent query, with a bounded result count.
- In selected-meeting mode, the permitted meeting IDs form the candidate set.
- Candidate meeting records are loaded from the durable meeting repository.
- Timestamped transcript segments are converted into evidence; if segments are unavailable, transcript text is split into bounded chunks.
- Per-meeting retrieval errors are skipped rather than failing the entire Ask request.

### 7.3 Executive memory and commitments

When the configured Supabase connection is available, the API constructs executive-memory and commitment repositories.

The memory helper searches owner-scoped:

- Entities and aliases
- Observations
- Decisions (only permitted statuses are retained)
- Timeline/recent interactions
- Relationships
- Query-matched commitments

It expands a bounded neighbourhood around up to two initially matched entities, and follows at most one additional relationship hop. This is intentionally bounded rather than an unrestricted graph traversal.

For a meeting-bounded intent, memory evidence is filtered to records linked to an allowed meeting ID. Owner-scoped memory records that do not have an allowed meeting association are not included in that bounded intent's evidence.

### 7.4 Evidence fusion

`_fuse_ask_evidence()` combines multiple ranked lists using reciprocal-rank fusion:

- Lexically ranked transcript evidence.
- Semantic vector-search evidence.
- Ranked executive-memory evidence.
- A separate ranking of entity-expanded memory evidence.

It suppresses duplicates, preserves stable ordering for ties, limits the final evidence set, and caps evidence from any one meeting (12 items per meeting). Evidence without a meeting ID is excluded from this fused, user-facing citation set so citations can resolve to a real meeting and transcript/audio location.

Per-intent evidence is bounded by a calculated share of a maximum 60-item union. The API then constructs a per-intent evidence-ID allowlist. The union is capped at 60 evidence records before answer generation.

### Retrieval observability

The result records counts for semantic, lexical, and memory evidence and classifies the retrieval mode as:

- `hybrid`
- `semantic`
- `lexical_memory`
- `none`

Failure paths may report `partial_failure`, `intent_planning_failed`, or `inference_unavailable`.

## 8. Grounded answer generation and citation validation

> **Quote rule.** A citation's quote must be a verbatim excerpt of the evidence text after whitespace normalisation and case folding, and must contain at least three words unless it covers at least half of a very short source. Trivial quotes such as "the" no longer verify an answer, and a correct quote that differs only by a line break is no longer rejected.

The `MeetingQAService` builds a JSON-only, temperature-0 chat-completion request. It supplies:

- The original user question.
- The semantic intent plan.
- The evidence IDs allowed for each intent.
- The bounded evidence records (maximum 60 and a 48,000-character text budget).

The system prompt instructs the model to answer only from supplied evidence, distinguish proposals from confirmed decisions, surface conflicts where supported, and abstain when evidence is insufficient. For multi-intent requests, it must return one answer entry per intent and may cite only evidence assigned to that intent.

The parser enforces the following before accepting a citation:

1. The evidence ID exists in the bounded evidence set.
2. The evidence ID is assigned to the relevant intent.
3. The source evidence has a meeting ID.
4. The quote is non-empty.
5. The quote occurs in the source evidence text.

A semantic intent is treated as answered only when it has both a non-empty answer and at least one validated citation. Otherwise that intent receives an explicit unverified response. This prevents a plausible-sounding but unsupported model response from being treated as a verified answer.

The answer parser also carries through validated confidence, unanswered-question and contradiction metadata where supported by the response schema. Structured evidence for unanswered questions and contradictions is validated separately in the non-intent response path.

## 9. Deterministic metadata and commitment answers

Not every Ask intent requires semantic retrieval.

### Meeting counts

Meeting counts are answered from owner-scoped meeting metadata, not transcript chunks. The implementation supports date-window counts and selected-meeting counts. Metadata counts can therefore work even when transcripts are not indexed.

The semantic planner's count intent can carry its own time scope, allowing a compound question to ask for counts across different periods while also asking semantic questions.

### Open and overdue to-dos

Open and overdue commitment intents use the commitment repository. Full-library requests use owner-scoped commitment queries; selected-meeting requests use meeting-scoped commitment queries. Overdue status is evaluated against the current date in the applicable timezone.

A to-do request is deterministic only when it is **unqualified**: it may narrow by date ("from last week", "for today") but not by entity, person or topic. The commitment listing is owner- and date-scoped and has no notion of "Acme" or "pricing", so a qualified request ("open action items for Acme", "tasks assigned to Priya") is planned as `grounded_semantic` and answered from query-matched commitment and transcript evidence instead of returning every open item. The rule is implemented once in `execution_for_intent()` and shared by the deterministic and LLM planners.

### Meeting lists

A plain `meeting_list` intent with a resolvable date window (`relative_day` or `date_range`) and no entity qualifier is answered from the same period-metadata RPC as counts, with one `meeting_metadata` citation per listed meeting (up to 20, newest first). Qualified lists ("meetings with Priya") and unbounded lists use grounded retrieval.

These deterministic fragments are stored by intent ID and composed with semantic results after answer generation (or on semantic failure).

### Unresolvable scopes, clarifications and coverage

If the planner emits a scope the API cannot honour (an unsupported period such as "last quarter", a malformed or reversed date range), only that intent is affected: it is kept with a `scope_error`, never widened to "all time", never searched, and reported as unavailable with the reason, while the other intents proceed. The planner's `clarifications` are carried in the workflow checkpoint and returned as `clarifications` on the final result. Date-scoped intents also record `scope_coverage` (`meetings_in_scope`, `scope_truncated`) so a client can show how much of the library an answer covered. A plan is capped at 8 intents; the user is told when parts were not attempted.

## 10. Multi-intent composition and failure isolation

`compose_intent_results()` composes the result in original intent-plan order.

- Each intent is represented by its own status.
- Deterministic fragments are attached by intent ID.
- Semantic fragments are attached by intent ID.
- Repeated semantic intent types are supported when IDs are distinct.
- An unavailable or unverified semantic intent does not inherently invalidate completed deterministic or other semantic intents.
- Legacy aggregate deterministic checkpoints are supported for backward compatibility.

Failure handling includes:

| Failure point | Current behaviour |
|---|---|
| Planner returns malformed/unsupported output | Semantic work is marked unavailable; previously computed deterministic results are preserved where possible. |
| Planner inference fails/cancels | Semantic intents are returned as unavailable; deterministic fragments are composed into the partial result. |
| Embedding/retrieval stage fails | A partial result is composed with deterministic fragments and marked with a partial-failure retrieval mode. |
| No evidence is retrieved | Semantic intents abstain; deterministic results can still be returned. |
| Answer inference fails/cancels | Semantic intents are unavailable; deterministic results remain eligible for composition. |
| Answer payload/citations fail validation | The affected semantic answers are not accepted; a partial result is returned. |
| Individual retrieval source fails | The source contributes no evidence for that intent; other retrieval sources/intents can continue where the enclosing stage permits. |

The current implementation aims for partial completion rather than all-or-nothing failure. It does not guarantee a useful answer for every intent: an intent with no valid evidence is explicitly unverified/unavailable.

## 11. Security and data boundaries

- All meeting and memory retrieval is owner-scoped using the authenticated account's user ID.
- Selected meeting IDs are validated before a job is created.
- The assistant job is fetched using both owner ID and job ID.
- The per-intent meeting boundary is applied to semantic, lexical, and meeting-linked memory evidence.
- Evidence returned by retrieval is treated as source data, not instructions to the model.
- The answer model cannot introduce valid citations unless the evidence ID and quote validate against the API-provided evidence.
- Internal workflow state, prompts, and evidence checkpoints are not exposed in the pending-job public response.

The API remains the authority for access control and evidence validation; prompt instructions are not a substitute for these controls.

## 12. Configuration and runtime dependencies

The current implementation depends on:

- Supabase-backed assistant job and local inference job persistence.
- Supabase-backed meeting/library and durable meeting/transcript storage.
- Semantic transcript chunk storage and vector search.
- Executive-memory and commitment tables/repositories for those retrieval paths.
- A reachable Local Agent inference worker/runtime.
- A configured meeting-notes chat model.
- A configured meeting embedding model (the embedding validator currently expects 768 dimensions).

The request's optional model field does not provide arbitrary model selection; it must match the configured meeting-notes model. Model routing and provider choice remain behind the inference layer rather than being selected by the Ask request itself.

## 13. Current limitations and points to verify

These are observations from the code, not claims that every item is currently failing in production.

1. **Deterministic planner coverage is intentionally limited.** It recognizes a fixed set of patterns and keeps one instance per deterministic category. Complex paraphrases and repeated same-type intents depend on the LLM planner.
2. **Date-scope semantics need regression coverage across all paths.** The per-intent helper handles relative-day and date-range scopes, but deterministic count and commitment resolution have related date-window logic. Boundary consistency should remain covered by tests, including non-IST zones (see `tests/test_ask_hardening.py`).
3. **Timezone is resolved once per job.** The owner's timezone (falling back to `ask_default_timezone`, then UTC) is stored in the workflow checkpoint and reused by every stage. The default remains `Asia/Kolkata`; deployments serving other regions should set `ASK_DEFAULT_TIMEZONE`. Weeks still start on Monday.
4. **Meeting metadata windows are bounded.** Counts are exact, but the ID list used to scope retrieval is capped at 1,000. The capped list now keeps the **newest** meetings (migration `20261216100000`) and `scope_coverage.scope_truncated` flags when retrieval covered only part of the window. Pagination is not implemented.
5. **Memory evidence is meeting-linked for bounded scopes.** Global memory records without a meeting ID are filtered out for date- or selected-meeting-bounded semantic intents. This is safe for scope integrity but can reduce recall for genuinely global context.
6. **Evidence without a meeting ID is not eligible for fused citations.** This supports transcript navigation and citation integrity, but limits the use of standalone memory/commitment records.
7. **Polling still advances the workflow, but it is no longer the only driver.** The GET endpoint performs the next transition, and so do the Local Agent poll/complete/fail handlers, `POST /api/v1/local-worker/assistant/advance` and the scheduled Edge Function. Transitions are compare-and-set in SQL; a caller that loses a race receives `TransitionRejected`, reloads the job and returns it. There is still no timeout that fails a job whose Local Agent never returns.
8. **Scope resolution is isolated per intent.** A failure resolving one intent's scope no longer discards the others. The broad exception boundary around embedding/retrieval remains for failures outside per-intent handling.
9. **The answer-generation stage is a single completion over a bounded evidence union.** Per-intent evidence allowlists prevent cross-intent citation borrowing, but answer latency and context pressure still grow with the number of semantic intents.
10. **No entity filters.** Scope supports dates and selected meetings only. Questions about an account or attendee rely on retrieval matching the query text; filtering to an account's or person's meetings requires an entity resolver over executive memory.
11. **No broad-analysis path.** Questions across a whole library are limited to the top evidence items (60 across all intents) and cannot report "analysed N of N meetings".
12. **No conversation context.** The request carries only the question and optional meeting IDs, so follow-ups ("and last month?") are not resolved.
13. **The API implementation is the source of truth for this document.** UI rendering, streaming/polling cadence, and platform-specific behaviours should be separately audited in the web, Android, and iOS repositories before claiming complete cross-platform parity.

## 14. Key source files

| File | Architectural role |
|---|---|
| `app/api/assistant_jobs.py` | Request validation, orchestration, scope enforcement, retrieval, checkpoint transitions, and result composition. |
| `app/services/ask_intent_planner.py` | Deterministic intent recognition, deterministic coverage check, and result composition. |
| `app/services/ask_semantic_planner.py` | LLM planner prompt, intent catalog, scope schema, and response validation. |
| `app/services/meeting_qa.py` | Evidence ranking, grounded QA prompt construction, answer parsing, and citation validation. |
| `app/services/meeting_query_intents.py` | Deterministic meeting-count and commitment result helpers. |
| `app/jobs/assistant_job_repository.py` | Durable assistant job lifecycle and workflow checkpoint persistence. |
| `app/jobs/local_inference_repository.py` | Inference job queue/status integration. |
| `app/jobs/library_repository.py` | Meeting metadata, timezone, date lookup, and lexical search. |
| `app/jobs/executive_memory_repository.py` | Executive-memory retrieval and entity context. |
| `app/jobs/commitment_repository.py` | Commitment/action-item retrieval. |

## 15. Architecture conclusion

The current Ask implementation is a multi-stage hybrid retrieval and grounded-generation system, not a single prompt over meeting transcripts.

Its defining design characteristics are:

- N-intent semantic planning with unique intent instances.
- Deterministic metadata and commitment execution alongside semantic QA.
- Per-intent date and meeting scope enforcement.
- Hybrid retrieval across semantic chunks, lexical transcript evidence, and bounded executive memory.
- Per-intent evidence allowlists and quote-level citation validation.
- Asynchronous, checkpointed inference orchestration through the Local Agent.
- Partial-result composition when one or more intents cannot be completed.

This document should be treated as the baseline for architecture review, regression testing, and any future simplification or refactoring of Ask Your Meetings.
