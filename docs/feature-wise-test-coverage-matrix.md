# Meeting Intelligence — Feature-wise Test Coverage Matrix (P0–P5)

**Baseline branch:** `feature/phase4-5-executive-memory-agents`  
**Baseline date:** 29 November 2026  
**Purpose:** Feature inventory and traceability baseline for expanding the acceptance suite. This is not a release sign-off.

## Scope and evidence rules

This inventory was assembled from the current branch trees and implementation-status documents in the API, Web, Android and iOS repositories. It maps implemented and documented product capabilities to the test layers that must validate them.

- **Feature present** means source code or a migration/documented implementation exists. It does not mean the feature is complete or working end to end.
- **Test authored** means a test exists in source or in the acceptance catalogue.
- **Executed** means a specific run on the recorded branch head produced an actual result.
- **Verified** requires passing execution evidence at the appropriate layer.
- A test count is not a coverage metric. Coverage is measured against feature behaviors, interfaces, failure modes and platform paths.

## Repository inventory

| Layer | Repository | Primary implementation footprint | Existing test footprint observed |
|---|---|---|---|
| API, workers and database | `SaurabhT2/whisper-platform-api` | FastAPI routes, schemas, repositories, workers, providers, Supabase migrations and Edge Function | Pytest modules, transactional SQL acceptance script, 715-case acceptance catalogue |
| Web | `SaurabhT2/whisper-platform-web` | Next.js workspace, Memory, Commitments, Agents, Integrations, API and Supabase clients | Playwright access-control E2E and optional authenticated Phase 4 E2E |
| Android | `SaurabhT2/voice-transcriber-android` | Native recording, local/cloud transcription, workspace, history, playback, actions, memory, sync | Kotlin unit tests and a small Compose instrumentation suite |
| iOS | `SaurabhT2/meeting-workspace-ios` | SwiftUI sign-in, recording, history, meeting detail, workspace and Executive Memory | CI build/syntax validation; no dedicated automated test target was found in the inspected tree |

## Feature-wise matrix

The rows below are feature groups, not an assertion that every sub-capability is complete. Each group must be decomposed into positive, negative, boundary, authorization, persistence, concurrency, recovery and platform scenarios where applicable.

| Phase | Feature group | Concrete behaviors in scope | Main implementation footprint | Required test layers | Coverage status / known gap |
|---|---|---|---|---|---|
| P0 | Service/API contract | Health/readiness, OpenAPI contract, error envelope, request validation, CORS, unsupported routes/methods | API main, health, config, CORS, schemas | API unit, contract, integration | API tests exist; full route/schema contract and dependency-degraded behavior need systematic coverage |
| P0 | Identity and session | Magic-link/session validation, JWT verification, refresh, expiry, sign-out, account identity | API auth/dependencies; Android SessionManager/Pkce; iOS SessionStore; Web Supabase client | API, client unit, platform E2E | Auth-gate E2E exists on Web/Android; full token lifecycle and iOS flow need execution evidence |
| P0 | Ownership and tenant isolation | Owner derived from verified identity; cross-user read/write/delete denial; list/count/pagination isolation | API repositories/routes; Supabase RLS and grants; all clients | API, DB/RLS, storage, adversarial E2E | Some owner-scoped tests and SQL checks exist; complete table × operation × role matrix remains required |
| P0 | Database integrity and migrations | Migration ordering, clean install, upgrade, constraints, FK ownership, indexes, rollback safety | Supabase migrations | DB migration, SQL integration, rollback | SQL assertions exist; clean-install/upgrade and full migration-chain repeatability need consolidated evidence |
| P0 | Storage and secrets | Private audio objects, signed URL generation/expiry, object ownership, secret isolation, service-role boundaries | Supabase Storage wrapper, config, API and client upload flows | Storage integration, security, API | Storage tests exist; exhaustive bucket/object policy and secret-leak scans needed |
| P0 | Privacy and lifecycle controls | Retention policy, export/delete semantics, account deletion dependencies, logs and sensitive-data minimization | API, migrations, storage, workers | DB, API, security, E2E | Multiple controls are documented; complete end-to-end deletion propagation and restore/backup behavior remain gaps |
| P0 | Operational reliability | Worker health/preflight, job lease ownership, idempotency, retries, stale-job recovery, scheduler observability | Worker runner, job repositories, CI | Unit, integration, fault-injection, ops | Selected worker tests exist; fault injection and multi-worker race coverage need expansion |
| P1 | Recording capture | Permission denied/granted, start/pause/resume/stop, foreground service, interruptions, storage full, lifecycle | Android recording services/controllers; iOS AudioRecorder; Web upload entry | Device, unit, platform E2E | Core implementation present; physical-device lifecycle/audio-route coverage is not established |
| P1 | Audio/file intake | Picker, MIME/container validation, size/duration limits, corrupt/truncated input, upload session and signed upload | API transcription routes/storage; Android/iOS clients | API, storage, client, E2E | API and client tests exist; format matrix and interrupted upload/resume paths need broader coverage |
| P1 | Local transcription | Model preparation, model availability, local inference, cancellation, language selection, result persistence | Android LocalTranscriber/WhisperModelManager; local worker and Faster-Whisper | Unit, GPU integration, device E2E | Unit coverage exists; GPU/model-version and device resource testing remain |
| P1 | Cloud/shared-worker transcription | Upload completion, durable job status, lease/retry, cancellation, worker processing and owner-scoped result retrieval | API transcription jobs, worker processor/runner, Android/iOS/Web clients | API, DB, worker integration, E2E | Backend test modules exist; complete client-to-worker-to-result E2E needs execution evidence |
| P1 | Transcript and diarization | Segment text, timestamps, speaker labels, overlap, aliasing, confidence and language handling | Worker diarization/Faster-Whisper; Android transcript components | Unit, golden audio, integration, UI | Selected diarization tests exist; reference-corpus quality and edge-case accuracy need quantified evaluation |
| P1 | Meeting notes and summaries | Template selection, note generation, decisions/actions extraction, human notes as context, job status/failure | API notes routes/services/workers and templates; clients | Unit, API, worker, golden-set, E2E | Backend test modules exist; semantic quality, hallucination and full workflow coverage remain |
| P1 | Live capture/transcription | Live chunk creation, sequencing, reconnect, ordering, partial/final transcript, cleanup | Android live capture/streaming; API/worker support | Device, protocol, worker, fault-injection | Feature exists in Android code; robust network interruption and retention cleanup need focused validation |
| P2 | Meeting history and detail | List, sort, filter, pagination, open detail, refresh, empty/error/loading states | Android workspace/history; Web main; iOS workspace/detail; API meetings | API, UI, E2E, cross-platform contract | Core flows exist; parity and large-history pagination need tests |
| P2 | Search and filters | Full-text search, transcript/speaker metadata, date range, meeting/speaker filters, empty results, invalid ranges | API library repository/routes; Web controls; Android HistorySearch | API, DB, unit, UI, E2E | API and Android search tests exist; platform filter parity and query edge cases remain |
| P2 | Folders and tags | Create/list/delete, assign/unassign, uniqueness, ownership, invalid references and concurrent updates | API library repository/routes, migrations, Android/Web clients | API, DB/RLS, UI, E2E | Implementation documented across clients; exhaustive cross-owner and concurrency coverage required |
| P2 | Transcript editing | Owner-scoped edit, validation, concurrent edit conflict, persistence, downstream artifact consistency | API library routes/repository; Android transcript UI; Web/iOS detail | API, DB, UI, E2E | API endpoint and client editing documented; version conflict and derived-artifact invalidation require tests |
| P2 | Bookmarks/highlights | Timestamped mark creation/list/delete, duplicate handling, invalid timestamps and playback navigation | API library; Android meeting marks | API, DB, UI | Android implementation exists; Web/iOS parity and timestamp-boundary coverage remain |
| P2 | Human notes | Create/list/update/delete notes, ordering, empty content, concurrent edits, notes included as labelled summary context | API library/notes worker; Android/Web/iOS | API, worker, UI, E2E | Notes implementation exists; active-recording capture and cross-client consistency need validation |
| P2 | Templates and auto-notes | Built-in/custom templates, section contracts, private templates, default template, opt-in auto-generation, multiple summaries | API notes templates/preferences/jobs; all clients | API, DB, worker, UI, E2E | Core functionality exists; template edit/delete and preference race/failure cases need coverage |
| P2 | Audio playback/export | Signed download, expiry, playback state/speed/skip silence, speaker navigation, clip/export behavior | Android audio player/playback; API signed audio route; Web/iOS | Device, API, storage, UI | Original audio export exists; advanced playback controls and shareable clips are partial |
| P2 | Speaker management | Speaker aliases, rename/correction, persistence, identity scope and transcript consistency | Android SpeakerAliases/SpeakerTranscript; API transcript model | Unit, API, UI, cross-platform | Android persistence exists; Web/iOS parity and cross-meeting alias semantics need tests |
| P2 | Follow-up drafts and sharing | Draft generation from notes/decisions/actions, tone, editing, share-sheet handoff, no autonomous send | API notes/services; Android/Web/iOS clients | Unit, API, UI, platform E2E | Draft and handoff paths documented; language/translation and handoff behavior need validation |
| P2 | My Actions | Action extraction/list, owner, status, due date, evidence, filters and reminders | API commitments/library; Android Actions; Web Commitments; iOS workspace | API, DB, UI, E2E | Core action rows/dashboard exist; reminders and lifecycle integration require more tests |
| P2 | Privacy centre and local-only mode | Consent, data-flow transparency, local-only enforcement, export-all/delete-all and independent retention | API, clients, storage and worker config | Security, DB, platform E2E | Documented as incomplete/partial; must not be treated as covered by generic P0 tests |
| P3 | Per-meeting Q&A | Question submission, retrieval, answer, evidence, job lifecycle, cancellation and retry | API meeting assistant/QA, embeddings, assistant jobs, worker; clients | Unit, API, DB, worker, E2E | Backend modules exist; client E2E and local-worker execution remain |
| P3 | Cross-meeting Q&A | Candidate meeting selection, owner-scoped history, selected meetings, full-library limitations | API retrieval/QA and clients | Retrieval integration, security, E2E | Hybrid retrieval exists; full-library candidate coverage remains limited |
| P3 | Citation and timestamp navigation | Exact quote validation, meeting/transcript reference, offsets, audio navigation and stale evidence | API QA schemas/services; Android/Web/iOS clients | Unit, contract, UI, E2E | Citation validation implemented; stale/deleted/edited evidence scenarios need broad coverage |
| P3 | Abstention and answer quality | No-evidence abstention, conflicting evidence, uncertainty, hallucination resistance and answer evaluation | API QA, prompts, retrieval and worker | Golden-set, adversarial, evaluation | Basic abstention exists; golden-set quality harness and multilingual evaluation remain incomplete |
| P3 | Saved answers and reports | Save/list/delete, selected-meeting reports, private ownership and report job lifecycle | API assistant routes/jobs; Web report builder; Android/iOS UI | API, DB/RLS, worker, UI, E2E | Saved answer flows exist; Android/iOS report UI and full job E2E remain gaps |
| P3 | Semantic and hybrid retrieval | Chunking, embeddings, vector search, lexical fallback, ranking fusion, filtering and retention | API embeddings/repositories; pgvector migrations; local worker | Unit, DB integration, retrieval evaluation, performance | Hybrid retrieval exists; full-library recall and embedding model regression evaluation need coverage |
| P3 | Multilingual retrieval | Language detection, multilingual embeddings, cross-language query and evidence | API provider/worker path | Golden-set, integration, evaluation | Documented as pending; tests should be added when implementation lands, not marked passing now |
| P3 | Unanswered questions and contradiction detection | Selected-meeting analysis, evidence-backed unanswered/contradictory claims | API meeting assistant and Web report display | Golden-set, adversarial, E2E | Initial analysis exists; automated quality evaluation and ingestion-time contradiction detection remain incomplete |
| P3 | Prompt/version/output governance | Prompt version, structured output validation, citation/quote integrity and injection resistance | API schemas/services/worker | Unit, adversarial, regression | Initial prompt versioning/output validation exists; systematic prompt-injection suite required |
| P4 | Memory entities and aliases | Create/update/delete entities, canonical names, aliases, ambiguous matches, no unsafe auto-merge | API executive memory repository/routes; DB migrations; Web/Android clients | API, DB/RLS, UI, E2E | Core implementation exists; alias collision and concurrent entity resolution need expansion |
| P4 | Memory observations and review | Evidence provenance, confidence, suggested/confirmed/rejected/corrected, entity linking/unlinking | API ingestion/repository/routes; clients | Worker, API, DB, UI, E2E | Core lifecycle exists; provenance integrity and review race tests need more depth |
| P4 | Relationships and timeline | Entity relations, meeting provenance, interaction timeline, deletion propagation | API executive memory and migrations; clients | API, DB, RLS, UI | Implemented in backend and Web; relationship cycles/invalid links and timeline consistency need tests |
| P4 | Decision Ledger | Proposed/accepted/rejected/implemented/reversed/superseded, revisions, optimistic concurrency and entity links | API executive memory repository/routes; DB revisions | API, DB transaction, concurrency, E2E | SQL/repository checks exist; lifecycle permutations and stale-client races need expansion |
| P4 | Commitment Ledger | Ingestion, confirmation/rejection, ownership, due-date preservation, carry-forward, closure evidence, event history | API commitments/repository; existing action_items; Web/Android | API, DB, UI, E2E | Core lifecycle implemented; duplicate, timezone, reassignment and carry-forward chains need more coverage |
| P4 | Executive search and briefing | Unified search, daily/weekly briefing, overdue/due-soon actions, entity meeting preparation | API executive memory; clients | API, DB, retrieval, UI, E2E | Implemented; ranking, date-boundary and large-result pagination need tests |
| P4 | Memory ingestion reliability | Idempotency, run status, attempts, failure, retry, source ownership and partial-write recovery | API worker/repository; DB RPCs/migrations | Unit, DB transaction, worker fault injection | Retry/idempotency checks exist; crash-at-each-write-boundary testing remains |
| P4 | Export, deletion and 365-day retention | Owner-scoped export, individual/full memory deletion, source cascade, retention schedule and exclusions | API executive memory, migrations, scheduled cleanup | DB, API, security, scheduled-job E2E | Some transactional SQL validation exists; actual scheduled purge and full deletion propagation need execution proof |
| P5 | Agent definitions and runs | Agent role/config, allowed capabilities, run state, input/output schema, evidence and audit | API agents/schemas/workflows | Unit, API, security, contract | Agent/control-plane code exists; specialist behavior and provider execution coverage need expansion |
| P5 | Workflow proposals and approval | Draft proposal, policy evaluation, human approval/rejection, stale approval, replay protection | API workflows/repositories; DB migrations; Web | API, DB, security, concurrency, UI | Approval infrastructure exists; end-to-end action and race testing remains |
| P5 | Execution and recovery | Worker claim/lease, fencing, retries, max attempts, dead-letter/reaper, compensation and audit | API workflow worker/repository; Supabase Edge Function and cron | Worker integration, DB concurrency, fault injection | Worker infrastructure exists; crash/restart and real side-effect evidence required |
| P5 | Reminders and notifications | Reminder policy, schedule, delivery state, retry, duplicate suppression and token lifecycle | API notifications/workflows; Android reminders; DB scheduler | API, DB, device, provider integration | Reminder infrastructure exists; push delivery and device behavior require real tests |
| P5 | Integrations and webhooks | Integration secrets, Vault references, signed delivery, SSRF/DNS rebinding, replay, retry and endpoint lifecycle | API integrations/workflows; DB/Vault; Edge Function | Security, API, receiver E2E, fault injection | Control plane exists; external provider/action integrations are incomplete and must be marked blocked/deferred where absent |
| P5 | Calendar/ICS | Calendar draft/event export, timezone, recurrence, escaping and safe handoff | API calendar/workflows; clients | Unit, API, parser/security, E2E | API surface exists; complete provider-backed calendar sync is not established |
| P5 | MCP and external tool access | Tool discovery, authentication, scoped permissions, approval gates, audit and revocation | API MCP/workflows | Contract, security, adversarial, integration | Initial MCP surface exists; real tool-provider interoperability and scope enforcement need validation |
| P5 | Audit and governance | Append-only audit, actor attribution, policy decision, immutable history and evidence correlation | API workflow repository; DB migrations | DB, API, security, concurrency | Audit schema/control exists; completeness and tamper-resistance testing need more depth |

## Cross-cutting test dimensions (apply to every applicable feature)

1. Happy path and each supported alternate path.
2. Required/optional field validation, malformed values and schema evolution.
3. Anonymous, owner, second owner, revoked session and privileged service role.
4. Data persistence, read-after-write, deletion and export consistency.
5. Duplicate request, idempotency key reuse and replay.
6. Concurrent create/update/delete, stale revisions and race conditions.
7. Network loss, timeout, provider outage, worker crash and process restart.
8. Retry limits, backoff, lease expiry, fencing and dead-letter handling.
9. Large payloads, empty data, maximum supported values and pagination boundaries.
10. Clock skew, timezone, daylight-saving transitions and date boundaries.
11. Accessibility, localization, screen lifecycle and platform-specific permissions.
12. Observability: safe logs, correlation IDs, metrics and absence of credentials/PII.
13. Performance: latency, throughput, memory, CPU/GPU, storage and large-history behavior.
14. Migration compatibility: clean install, previous-version upgrade and rollback/forward recovery.
15. Regression across API, Web, Android and iOS where the feature is shared.

## Initial coverage inventory and known automation gaps

| Repository/layer | Evidence present in inspected branch | Gap that must be closed |
|---|---|---|
| API | Pytest modules for auth/health, transcription, workers, notes, library, Q&A, memory, commitments and workflows; SQL acceptance file | Build a feature-to-test traceability map; add missing tests for untested routes, branches, failure paths, security and concurrency |
| Database | Supabase migrations and transactional SQL acceptance checks | Exhaustive RLS table/operation/role matrix; migration clean-install/upgrade; scheduled retention and worker-race validation |
| Web | Playwright access-control tests and optional authenticated Phase 4 tests | Authenticated feature journeys, CRUD/error states, cross-user isolation and browser-level Phase 2/3/5 workflows |
| Android | Kotlin unit-test files across audio, playback, history, storage, session, transcript and URL helpers; one Compose entry-acceptance test class | ViewModel/repository tests, recording service/device tests, authenticated workspace journeys, offline/reconnect, Phase 3–5 workflows |
| iOS | CI validates Swift syntax, Info.plist and simulator build; SwiftUI implementation present | Dedicated unit/UI test target, auth/recording/upload/transcription/notes/memory E2E |
| Cross-platform | Shared API contracts and common backend | Contract tests generated/run against all clients; parity matrix and same-fixture E2E |

## Expansion workflow

1. Freeze exact commit SHAs for all repositories before each coverage run.
2. Convert each row above into individually numbered feature capabilities (retain existing roadmap IDs where the source plan defines them).
3. Map each capability to current automated tests and acceptance case IDs.
4. Mark missing dimensions as **not covered**, not implicitly covered by neighboring cases.
5. Add tests to the relevant API, DB, Web, Android and iOS suites; keep the acceptance catalogue as the cross-layer index.
6. Execute the tests on the same frozen branch heads and attach run/evidence references.
7. Update implementation and coverage status independently.

**No fixed test-count ceiling applies.** Test volume is an output of the feature inventory and risk analysis, not a target.
