# Meeting Intelligence — Phase 0–6 Master Tracker

**Baseline:** 30 November 2026  
**Status:** Independent implementation review; not a release sign-off  
**Implementation workstream:** `feature/phase0-foundation-closure`  
**Repository owner:** `SaurabhT2`

## Purpose and source of truth

This document is the source-controlled cross-repository status dashboard for the 173 roadmap features in Phases 0–6. This Markdown file is the GitHub-maintained engineering dashboard and implementation backlog. The companion [Phase 0–6 feature inventory (CSV)](phase0-6-feature-inventory.csv) is versioned in this same repository and contains the complete 173-row feature inventory, phase-wise status, acceptance gaps, repository mapping, test references and execution status. GitHub is the sole source of truth; do not maintain a separate local tracker copy. Stable feature IDs are used across all repositories.

## Phase summary

| Phase | Features | Implemented | Partial | Pending | Deferred | Unverified / not implemented |
|---|---:|---:|---:|---:|---:|---:|
| Phase 0 | 22 | 2 | 20 | 0 | 0 | 0 |
| Phase 1 | 35 | 24 | 8 | 2 | 0 | 1 |
| Phase 2 | 39 | 15 | 16 | 8 | 0 | 0 |
| Phase 3 | 19 | 6 | 8 | 3 | 2 | 0 |
| Phase 4 | 26 | 19 | 6 | 0 | 0 | 1 |
| Phase 5 | 22 | 13 | 9 | 0 | 0 | 0 |
| Phase 6 | 10 | 7 | 3 | 0 | 0 | 0 |
| **Total** | **173** | **86** | **70** | **13** | **2** | **2** |

The totals reconcile: 86 implemented + 70 partial + 13 pending + 2 deferred + 2 unverified = 173 features. P0-16 moved to Implemented after all 11 owner decisions were approved and recorded on 30 November 2026. These are implementation statuses, not acceptance-complete counts.

**Baseline caveat:** Phase 0–5 statuses are carried forward from the 29 November audit and have not all been independently re-audited row by row in this 30 November refresh. Phase 6 reflects the 30 November implementation snapshot. P0-07 has advanced from Pending to Partial on the current implementation branches (API heartbeat persistence and Android/Web/iOS status banners); migration application and cross-client acceptance remain open. Statuses describe implementation evidence, not release approval.

## Repositories in scope

| Layer | Repository |
|---|---|
| Android | `SaurabhT2/voice-transcriber-android` |
| API / workers / Supabase | `SaurabhT2/whisper-platform-api` |
| Web | `SaurabhT2/whisper-platform-web` |
| iOS | `SaurabhT2/meeting-workspace-ios` |

A common branch name does not imply identical commit histories. Record the exact head SHA for each repository before acceptance runs.

## Feature-level tracker

The companion CSV is the row-level register for **all 173 features across Phases 0–6**. It explicitly lists each feature ID, feature name, current status, remaining acceptance work, repository/layer, test reference, test execution status and Wave 1 priority. Update the feature row first, then reconcile the phase summary; never update only aggregate numbers.

## Phase 0 — implementation backlog

**Target:** Close the remaining 20 Partial features. P0-10 and P0-16 are Implemented; P0-10 still requires final acceptance evidence.

| ID | Feature | Status | Remaining work / acceptance gap | Repository / layer |
|---|---|---|---|---|
| P0-01 | Android live transcription V1 | Partial | Multi-device and supported-Android-version acceptance; final release gates | Android, API |
| P0-02 | Live-chunk backend E2E | Partial | DB RPC claim/renew/complete/retry/terminal-fail flow passes transactionally with previous-chunk context and language detection; API worker/repository and AAC support are implemented; added `scripts/accept_live_chunk_pipeline.py` for real authenticated Storage→GPU→DB acceptance on the target workstation; the acceptance script now also verifies that the session is closed, detected language is persisted and every succeeded chunk contains non-empty transcript text; the script now rejects duplicate/conflicting HTTP 409 upload and row-insert responses rather than counting them as successful; ten status-contract cases and six chunk-window cases passed in API CI run 46394369249 (361 tests total); real GPU E2E and Android live/final transcript verification remain pending. Run it with consent-cleared speech audio and verify Android live text/final transcript | API, Supabase, Android |
| P0-03 | Migrations, RLS and storage policies | Partial | Two-user meeting/live-session owner isolation, chunk insert/close transition, Storage prefix and service-only queue tests pass. Clean local bootstrap and Phase 0 security acceptance passed in API CI run 46672421971; migration-version uniqueness validation passed. The signed-upload contract check passed for the private 50 MiB bucket, two-hour JWT expiry claim, wrong-path rejection and fresh-token upload. The two-hour local expiry soak remains unrun. API tests also cover owner-scoped upload paths, idempotent retries and cross-owner completion rejection | API, Supabase |
| P0-04 | Offline recording and upload recovery | Partial | Android scans for unlinked local M4A recordings after restart; WorkManager persists a network-constrained Shared GPU retry with exponential backoff and an idempotency key; four staging tests cover filesDir persistence, restart reuse, filename sanitization and interrupted-copy cleanup. Android CI run 46382025832 passed unit tests, lint, debug APK assembly and 16 KB alignment; emulator acceptance was skipped on this branch. Validate actual process-death/network recovery, retry exhaustion and cancellation on target devices | Android, API |
| P0-05 | GPU worker processing and recovery | Partial | Existing transcription leases plus live-chunk lease renewal/recovery are implemented; ephemeral Supabase CI now verifies expired-lease reassignment, stale-worker fencing, replacement-worker renewal and completion; added a concurrent-dispatch regression test proving the scheduler semaphore permits only one active worker invocation, and hardened GPU telemetry parsing with tests for malformed/out-of-range samples; both passed in API CI run 46394369249 (361 tests total). Still verify long-running GPU inference, VRAM headroom and interactive concurrency on the target workstation | API, local worker |
| P0-06 | Production API configuration | Partial | Removed the Vercel preview default from Android, Web and iOS; all three now fail closed to `https://api.example.invalid`. Set an approved local/non-Vercel test API in developer-local configuration and verify connectivity; production host remains unapproved and release configuration must stay fail-closed | API, Web, Android, iOS |
| P0-07 | PC/GPU agent online-offline status | Partial | API runner publishes independent multi-instance heartbeats; Whisper test DB table and least-privilege grants are applied; Web/iOS banners poll the API; Android banner is now wired with parser tests; verify live PostgREST service-role calls, heartbeat freshness and client acceptance on devices/browsers | API, local worker, clients |
| P0-08 | Processing progress and job visibility | Partial | Consistent progress visibility on all clients | API, Android, Web, iOS |
| P0-09 | Structured error reporting | Partial | API now returns stable error code/message/retryable/request_id fields and X-Request-ID; validation details omit raw input and existing detail remains compatible; wire client error-code presentation and run API/client regression tests | API, all clients |
| P0-10 | Android CI, lint, unit tests, APK and alignment | Implemented | Run final Phase 0 acceptance and instrumentation on the frozen branch head | Android |
| P0-11 | iOS and Web integration verification | Partial | Final Web build and iOS compilation/integration verification | Web, iOS |
| P0-12 | Crash reporting and recording recovery | Partial | Added local-only `recording_recovery.marker` with active filename and start timestamp; it survives process death, prioritizes the marked orphan in recovery UI and clears on normal stop or recovery selection. Android CI run 46382025832 passed unit tests, lint, debug APK assembly and 16 KB alignment; emulator acceptance was skipped on this branch. Validate force-stop/process-crash behavior and interrupted MediaRecorder file readability on physical devices; no external crash SDK or meeting-content telemetry | Android |
| P0-13 | Document processing data flows | Partial | Added `docs/phase0-data-flows-and-privacy.md` covering local, shared-GPU, live-chunk, notes and cloud-routing boundaries; still reconcile each flow with runtime code and verify retention/deletion behavior | All repositories |
| P0-14 | Privacy copy matches processing | Partial | Android README now discloses live-chunk upload, unverified deletion and configured notes endpoint; verify in-app consent/copy and equivalent Web/iOS disclosures against the data-flow matrix | Android, Web, API, iOS |
| P0-15 | Feature flags and release configuration | Partial | Added typed API feature-flags endpoint and env-controlled release switches (cloud inference off by default); wire flags into Android/Web/iOS controls and validate release build configuration | API, all clients |
| P0-16 | Record Phase 0 decisions | Implemented | All 11 owner decisions approved and recorded in `docs/phase0-owner-decisions.md` on 30 November 2026; apply these approved constraints to downstream work | Product, all repositories |
| P0-17 | Documentation matches code | Partial | Android README NDK requirement corrected to CI's NDK 28.0.13004108; add/verify live and notes API contract docs, production API config, and cross-repository build/config consistency | All repositories |
| P0-18 | Scheduler v2 and VRAM measurement | Partial | Added strict queue order (live → interactive Q&A → notes → batch transcription), single-permit serialized inference scheduler and a no-cost NVIDIA VRAM sampling script; run large-v3 + Ollama measurements on the target GPU and record headroom | API, local worker |
| P0-19 | Server-side live-chunk retention | Partial | Owner-approved 24-hour retention. Added migration `20261130130000_p0_19_final_transcript_marker.sql` after resolving its version collision with the Phase 6 venues/events migration. It adds a durable owner-scoped `final_transcript_id` / `final_transcript_marked_at` schema marker and service-role-only idempotent RPC; deleting the final transcript clears the reference and blocks retention. Retention requires a closed session, a marker at least 24 hours old, and all chunks terminal; the worker fails closed if marker fields are absent. Retention worker/repository tests passed in API CI run 46394369249; local migration and Phase 0 security acceptance passed in run 46672421971. The marker RPC is not yet wired into final-transcript completion; cleanup remains disabled by default | API, Supabase |
| P0-20 | Golden-meeting evaluation set | Partial | Added 10 synthetic text-only fixtures in English, Hindi, Marathi and Hinglish with expected decisions/actions/questions; add consent-cleared/synthetic audio, approve languages and human-review annotations before ASR-quality gates | API, local worker |
| P0-21 | Parity scorecard baseline | Partial | Agree weights and measure baseline capability scores | Product |
| P0-22 | Port hardening fixes to iOS | Partial | Final Xcode build, device testing and parity verification | iOS |

## 1 December integration validation

- API PR [#3](https://github.com/SaurabhT2/meeting-intelligence-api/pull/3) merged Phase 0 foundation closure, Phase 5 workflow-control-plane hardening and Phase 6 location intelligence into `feature/phase6-location-intelligence` at merge commit `a76db15f507993e12ec0f33603c84ed4499aa1c9`. The API `main` branch has not been changed.
- API CI run [46672421971](https://github.com/SaurabhT2/meeting-intelligence-api/actions/runs/46672421971) passed API lint/format/pytest, migration-version uniqueness, local Supabase Phase 0 security and signed-upload acceptance, Phase 5 workflow-control-plane acceptance, and Phase 6 location plus venue/event acceptance.
- Web browser access-control E2E ran against the public Web repository: 3 tests passed; 2 authenticated data-flow tests were skipped because dedicated E2E credentials are not configured.
- The API Phase 6 branch preserves `vercel.json` with automatic Vercel Git deployments disabled. No Vercel deployment was performed.
- The final-transcript marker is not yet wired into final-transcript completion, the two-hour signed-upload expiry soak remains outstanding, and physical-device acceptance remains open. Feature statuses remain Partial where those gates are not met.

## 30 November implementation log

### P0-03 / P0-05 — owner-scoped upload and lease-recovery acceptance

- CI run [46375541787](https://github.com/SaurabhT2/whisper-platform-api/actions/runs/46375541787) completed successfully: Ruff lint passed, 159 files formatted, **320 API tests passed**, and the ephemeral local Supabase security acceptance passed.
- Added API tests for stable idempotency keys scoped to the authenticated owner, distinct object paths across owners, and rejection of cross-owner `complete-upload` calls before Storage is probed.
- Expanded the Supabase acceptance transaction to claim a live chunk with worker A, expire its lease, reclaim it with worker B, prove worker A can no longer renew, and prove worker B can renew and complete the chunk.
- P0-03 now has CI coverage for the documented two-hour expiry claim, private bucket configuration, path binding and fresh upload; actual HTTP rejection after the two-hour expiry still requires a two-hour soak. P0-05 remains Partial pending long-running inference, VRAM headroom and interactive-concurrency measurements on the target workstation.


### P0-07 — multi-instance heartbeat aggregation

- API commit `044019dcd862729cdb24bde93279975553107580`: worker liveness now aggregates all worker-instance heartbeat rows. A fresh online worker is no longer masked by a newer shutdown record from another instance.
- API commit `8f8f6fe27d8900a4a2973dea19e40ec6dbc44f3e`: added regression tests for mixed online/offline worker instances and the all-stale/offline case.
- Targeted local test execution against the updated repository module and test cases: **8 passed**. Ruff is not installed in the available execution environment, and no full-repository GitHub Actions run was returned for the latest commits; full API CI remains unverified.
- Supabase migration `20261130062847_p0_07_worker_heartbeats` was applied to the existing Whisper test-data project. The table exists with RLS enabled; anon/authenticated SELECT is denied and service_role SELECT/INSERT/UPDATE/DELETE is granted. The source migration is checked in as `supabase/migrations/20261130062847_p0_07_worker_heartbeats.sql`.
- Android now renders the worker status banner in the main workspace and includes parser unit tests for online, unknown and invalid statuses. Web and iOS status polling now refuses `.vercel.app` hosts to avoid background traffic to Vercel while deployment integration is disabled.
- Web CI now includes the Phase 0 branch in push and pull-request triggers. API browser acceptance now checks out the matching Phase 0 Web branch instead of the Phase 6 branch.
- The API's actual PostgREST service-role request, heartbeat freshness, and device/browser acceptance remain unverified; no GitHub Actions pass is claimed. P0-07 therefore remains **Partial**.

### P0-02 / P0-05 / P0-18 — live queue worker and scheduler

- Added `LiveChunkRepository` using the existing `claim_live_chunk`, `renew_live_chunk_lease`, `complete_live_chunk` and `fail_live_chunk` RPCs. The service-role execute grants for all four functions were verified in the Whisper test-data project.
- Added `LiveChunkWorker`, reusing the existing Faster-Whisper processor, supporting raw ADTS AAC, preserving previous-chunk prompt context, and shifting segment/word timestamps back to the source recording timeline.
- Integrated the live worker into the main local agent. Queue priority is now live chunks → interactive Q&A → meeting notes → batch transcription. A single-permit scheduler serializes work in this process; active inference is not preempted.
- Added repository, worker, AAC validation and scheduler unit tests. These tests have been committed but have **not yet been executed**; no CI pass is claimed.
- Ran a non-destructive Supabase transaction through the real live queue RPCs: claim chunk 0, renew lease, complete chunk 0, claim chunk 1 with previous text context, retry a temporary failure, reclaim attempt 2, then record a terminal failure. Verified chunk 0 succeeded, chunk 1 failed as expected, and detected language became `en`. The transaction was rolled back; no synthetic user/session/chunk rows remain.
- Added `scripts/measure_gpu_vram.py` and `docs/phase0-scheduler-vram.md` to capture total and per-process VRAM while large-v3 and Ollama are loaded. Actual target-workstation measurements remain outstanding.
- Added two worker tests for lease heartbeat during long-running inference and refusing to commit after lease renewal fails. Both are included in the latest passing API suite: **322 tests passed**. Target GPU long-running inference and VRAM measurements remain pending.
- P0-02, P0-05 and P0-18 remain **Partial** until integration tests and hardware measurements pass.

### P0-14 — recording data-flow disclosure

- Updated Android recording and live-transcription copy to distinguish local-only processing, live beta chunk uploads to the private workspace, and explicit Shared GPU full-recording uploads. The UI now states that live chunk cleanup is not enabled yet.
- Reviewed iOS recording copy: it already states that audio remains on-device until the user explicitly uploads it for private GPU transcription. No iOS live capture path is exposed in this reviewed screen.
- Web/API disclosure and final retention language still require review; P0-14 remains Partial.

### P0-09 — structured API error envelope

- Added request correlation IDs, stable HTTP status codes, retryability classification, sanitized validation errors and generic 500 responses that do not expose internal exception details.
- Kept the legacy `detail` field for compatibility with existing clients. Added API contract documentation and tests for HTTP, validation and unhandled errors.
- Tests have not yet been executed; Android/Web/iOS still need to display actionable error codes and recovery guidance. P0-09 remains Partial.

### P0-04 / P0-12 — local audio recovery

- Added `AudioLinkStore.unlinkedRecordings`, which finds valid-sized M4A files in the private recordings directory that are not linked to a local transcript, meeting or job.
- Added Android startup/resume discovery and a Transcribe-tab recovery panel. Users can restore a file and continue with Local or Shared GPU processing after an interrupted app/process session.
- Added Android unit tests proving linked recordings and invalid/small files are excluded, retry classification is bounded, and imported audio is staged atomically under persistent `filesDir/pending_uploads` for WorkManager recovery. The retry worker is already network-constrained with exponential backoff and owner/idempotency checks; physical-device process-death and network-interruption acceptance remains pending.
- Added a local-only `recording_recovery.marker` marker for active capture. The recovery UI prioritizes the marked orphan; the marker is cleared on normal stop or when the user selects the recovered file. Four marker tests are committed; force-stop/crash acceptance on physical devices remains pending. No third-party crash SDK or audio/transcript telemetry is enabled.

### P0-16 — owner decision register

- Added `docs/phase0-owner-decisions.md` with recommended defaults for self-hosted/small-team first, live transcription beta, curated templates, explicit cloud opt-in, English/Hindi/Marathi/Hinglish benchmarks, iOS parity, non-Vercel API hosting, consent/biometric limits and 24-hour live-audio retention.
- All 11 decisions were approved by the owner on 30 November 2026 and recorded in the decision register. P0-16 is Implemented. Cloud inference and retention cleanup remain disabled by default; no production API endpoint is selected.

### P0-15 — release feature flags

- Added environment-controlled flags for live transcription, shared-GPU transcription, meeting notes, meeting assistant and cloud inference.
- Added `GET /api/v1/features` with a typed response. Meeting notes and assistant are reported unavailable when their local inference endpoint is not configured; assistant additionally requires an owner ID. Cloud inference defaults to false and requires explicit configuration.
- Added API unit tests for disabled feature states and cloud/assistant gating. Tests have not yet been executed. Android/Web/iOS clients do not yet consume the endpoint, so P0-15 remains Partial.

### P0-20 / P0-21 — evaluation set and parity baseline

- Added ten synthetic, text-only golden meeting fixtures covering English, Hindi, Marathi and Hinglish. Each has expected decisions, actions, open questions and speaker/timestamp evidence. The JSON file was parsed successfully and contains ten meetings.
- The fixture set does not yet include audio, so it cannot measure WER/CER, diarization, noise robustness or timestamp drift. Languages and annotations remain provisional pending owner confirmation and human review.
- Added `docs/phase0-parity-scorecard.md` with the proposed nine capability weights and scores. The provisional weighted coverage computes to 24.75%; this is capability coverage, not a quality or release score.
- P0-20 and P0-21 move from Pending to Partial; audio fixtures and owner approval remain open.

### P0-19 — guarded live-chunk retention

- Added the server-side retention repository and worker for closed sessions, terminal chunks, 24-hour grace windows and cursor-paged orphan scanning. Storage deletion remains idempotent for already-missing objects.
- Added migration `20261130100000_p0_19_final_transcript_marker.sql` with an owner-scoped foreign key to a durable final transcript, a server timestamp, and a service-role-only idempotent RPC that only marks closed sessions against an `is_final=true` transcript owned by the same user. Deleting that transcript clears the foreign-key reference but retains the marker timestamp, so the retention query excludes the session and fails closed.
- The retention repository now selects only closed sessions with a non-null marker older than 24 hours. The worker independently checks both marker fields before deleting session objects; sessions without the marker remain untouched. Orphan deletion still requires no matching chunk row and an object older than 24 hours.
- Added repository/unit tests and extended the local Supabase SQL acceptance for marker ownership, role restrictions and idempotent marking. These tests and the new migration have not yet passed a fresh CI run.
- The final transcript completion flow is not yet calling the marker RPC. Until that integration and its acceptance pass, no sessions qualify for deletion in normal operation. `LIVE_CHUNK_RETENTION_ENABLED` remains false by default; no Storage objects have been deleted.
- P0-19 remains **Partial**.
### P0-13 / P0-14 / P0-17 — data flows, privacy and documentation

- Added `docs/phase0-data-flows-and-privacy.md` with separate local, shared-GPU, live-chunk, notes and cloud-routing paths, plus explicit unverified retention/deletion claims.
- Updated Android README to disclose live audio chunk upload, the absence of verified immediate chunk deletion, and the configured notes inference endpoint. Corrected its NDK requirement from 25.2.9519653 to the CI workflow's 28.0.13004108.
- P0-13, P0-14 and P0-17 remain Partial until Web/iOS in-product disclosures and all live/notes runtime flows are checked against this matrix.

### P0-03 — database and security audit

- Supabase project `Whisper` is on the Free plan. Audit performed read-only on 30 November 2026; no DDL, grants, policies, Storage settings or Auth settings were changed.
- All inspected public tables have RLS enabled. No anon SELECT/INSERT privileges were found on inspected public tables.
- `meeting_notes_jobs`, `meeting_assistant_jobs` and `meeting_assistant_chunks` have no RLS policies, but authenticated has no table privileges and service_role has the required privileges. Preserve this intentional service-only queue design; do not add client policies just to clear the INFO advisor.
- `meeting-audio` is private, limited to 50 MiB, with an explicit MIME allowlist. The only authenticated Storage object policy is scoped to live chunk uploads under the caller's own `live/{uid}/...` prefix.
- The five live-transcription RLS init-plan warnings have been remediated by migration `20261130062909_p0_live_transcription_rls_initplan`; policy verification confirms the original owner, session-state, chunk-state, and object-path predicates remain intact. Performance Advisor no longer reports `auth_rls_initplan`.
- Transactional two-user tests on the existing Whisper test-data project confirmed own-meeting reads = 1, cross-owner reads = 0 for both users, and cross-owner insert = blocked. The transaction was rolled back; no synthetic users or meetings remain.
- Live-session tests confirmed owner create/chunk insert/close transition succeeds, cross-owner live-session reads = 0, cross-owner chunk insert = blocked, and updates after close affect 0 rows. The transaction was rolled back; no synthetic users, sessions or chunks remain.
- Transactional Storage policy tests confirmed the authenticated caller can insert under their own `live/{uid}/...` prefix, cannot insert under another user's prefix, and cannot read the object via authenticated SELECT. The transaction was rolled back; no Storage rows remain.
- Queue grant checks confirmed authenticated has no SELECT/INSERT/UPDATE on `meeting_notes_jobs`, `meeting_assistant_jobs` or `meeting_assistant_chunks`, while service_role has those privileges. Signed URL expiry and actual object byte transfer remain untested.
- Restored `supabase/migrations/20261127143152_hardened_live_transcription.sql` as a clearly labelled reconstruction from the applied schema, policies, grants and function definitions. It is not claimed to be byte-identical to the original SQL editor script; validate it on a clean disposable database before using it as a bootstrap source.
- Security Advisor reports leaked-password protection disabled. Supabase documents this as Pro+; the organization is Free, so do not upgrade or incur cost solely to clear this warning.
- Supabase no longer automatically exposes newly created public tables to the Data API. The heartbeat migration explicitly grants CRUD only to `service_role` and revokes all table privileges from `anon` and `authenticated`. This satisfies the database privilege layer; an actual PostgREST request from the API service is still required to verify end-to-end exposure.
- Applied migration history includes `20261127143152_hardened_live_transcription`, but the source file was not located at its expected path in the reviewed API branch. Reconcile migration source before additional schema changes.
- Full evidence and SQL audit summary: [Phase 0 database security audit](phase0-database-security-audit-2026-11-30.md).
- P0-03 remains **Partial** pending an actual signed-upload token expiry test against Storage. Two-user owner isolation, live-session lifecycle, Storage path isolation, service-only queue-role checks and API upload-path owner isolation/cross-owner completion rejection are covered by tests. Clean `supabase db reset` also passes. CI run [46373664144](https://github.com/SaurabhT2/whisper-platform-api/actions/runs/46373664144) completed successfully (API quality: Ruff lint/format and 317 tests; local Supabase security acceptance: pass). All 60 applied migration versions now have matching checked-in filenames; the two missing Phase 5 sources were reconstructed from the existing database catalog and labelled as reconstructions. No hosted database migration was applied during this source reconciliation.

## Status definitions

| Status | Meaning |
|---|---|
| Implemented | Code or infrastructure is present in the reviewed branch; this does not imply integration, acceptance or release readiness. |
| Partial | Some components exist; stated capability gaps remain. |
| Pending | Sufficient implementation evidence was not found. |
| Deferred | Explicitly deferred and not a current phase exit requirement. |
| Unverified | Evidence is insufficient to confirm implementation or expected UX. |
| Not automatable | Use only when a specific test is technically infeasible; document the reason and review evidence. |

## Mandatory completion rule

A roadmap feature may be marked **COMPLETE** only when all applicable conditions are satisfied:

1. Implementation exists on the reviewed branch head and the commit SHA is recorded.
2. API, database, worker and required client integrations are complete.
3. Required platform coverage is documented (Android, Web and iOS as applicable).
4. Acceptance cases have been executed against an approved non-production environment.
5. Actual result, pass/fail/blocked status and evidence link are recorded.
6. Security, privacy, ownership, deletion and failure-recovery checks pass where applicable.
7. No unresolved blocker remains for the feature's intended use.

A phase is **RELEASE COMPLETE** only when every mandatory feature and phase exit criterion is complete, required CI/build checks pass on the same frozen baseline, and end-to-end acceptance is signed off.

## Wave 1 — release-critical foundation completion

Execute in this dependency order; retain Partial until each acceptance gate passes:

1. **P0-16 — owner decisions:** approved and recorded; use the approved defaults as constraints for downstream implementation.
2. **P0-03 — database and Storage security:** reconcile migration history; pass clean bootstrap, owner-isolation, queue-role and signed-upload tests.
3. **P0-02 — live-chunk backend E2E:** pass actual audio Storage → GPU worker → Android transcript flow.
4. **P0-05 — GPU worker recovery:** pass long-running inference, lease expiry/recovery and serialized-workload tests.
5. **P0-04 — offline recording/upload recovery:** pass durable retry and process/network interruption recovery.
6. **P0-12 — crash and recording recovery:** validate interrupted media recovery and approve/implement crash telemetry.
7. **P0-19 — live-chunk retention:** prove safe session/orphan cleanup; keep deletion disabled until retention and transcript-finalization policy is approved.

**Wave 1 guardrails:** no Vercel deployment, no paid infrastructure, no production migration replay, and no activation of cloud inference or audio deletion. The 24-hour retention policy is approved, but deletion remains disabled until the durable final-transcript marker and eligibility acceptance gate are implemented.

## Phase 0 execution sequence

1. Freeze and record exact commit SHAs for all four repositories.
2. Audit the current Phase 0 implementation before editing; retain working behavior.
3. Implement all Partial and Pending gaps in dependency order, splitting work by API/worker, Android, Web and iOS.
4. Add or update automated tests alongside each code change.
5. Run unit, integration, database/RLS, platform build and end-to-end acceptance checks.
6. Update feature status only from code and test evidence; keep Partial until all exit criteria pass.
7. Record any blocker with owner, dependency, reproduction and next action.

**Deployment guardrail:** Do not trigger Vercel deployments or preview builds during this workstream. Use repository-level tests and non-deployment CI only. The user has authorized use of the existing Whisper Supabase project as a test-data environment; this does not authorize production releases, provider activation or unrelated external side effects.


### Wave 1 — P0-03 signed-upload expiry acceptance added

### Wave 1 — P0-05 worker lease-recovery tests added

- Extended `tests/test_live_chunk_worker.py` with a long-running inference case that proves the heartbeat renews the queue lease while processing is active.
- Added a lease-loss case proving the worker does not commit transcript output after a renewal failure; it leaves recovery to the queue rather than writing under a stale lease.
- Both tests are committed. CI execution is pending; target GPU long-running inference, VRAM headroom and interactive concurrency still require workstation validation.


- Added `scripts/accept_signed_upload_expiry.py` to exercise the actual local Supabase Storage HTTP API using the ephemeral local service-role key only.
- The acceptance creates a short-lived signed upload URL, verifies a fresh token can upload a synthetic object, waits past a one-second expiry, and verifies the expired token is rejected. It removes the synthetic object in a `finally` cleanup path.
- Wired the script into the existing `supabase-phase0-security` GitHub Actions job after database/RLS acceptance. No hosted Supabase project, production credentials, paid service, or Vercel deployment is involved.
- The script and workflow are committed; the resulting CI execution has not yet been returned. P0-03 remains **Partial** until that job passes.


### Wave 1 — P0-02 live pipeline acceptance strengthened

- Extended `scripts/accept_live_chunk_pipeline.py` to verify the owner can read the completed session, the session is closed, detected language is persisted, every uploaded chunk reaches a terminal state, and every succeeded chunk contains non-empty transcript text.
- The acceptance still requires a consent-cleared speech recording, a valid authenticated test-user session and the local GPU worker. It has not been executed in this environment; no E2E pass is claimed.


### Wave 1 — P0-04 Android retry-path audit

### Wave 1 — P0-04 persistent upload staging tests added

- Extracted the imported-audio staging operation into a testable helper while retaining the production path under `context.filesDir/pending_uploads` (not cache storage).
- Added four Android unit tests covering persistent path and reuse after a new process/store instance, sanitized filenames, empty input rejection, and removal of partial files after an interrupted copy.
- Android CI unit tests, lint, debug APK assembly and 16 KB native-library alignment have all passed with these tests included. Real process-death/network interruption and WorkManager cancellation acceptance still require a target device; P0-04 remains **Partial**.


- Reviewed `CloudUploadRetryWorker` in `SyncWork.kt`: it is enqueued before foreground Shared GPU upload, constrained to connected network, uses exponential backoff, validates the signed-in owner, and reuses the foreground upload's idempotency key. The foreground path cancels the retry only after upload creation succeeds.
- Existing `CloudUploadRetryTest.kt` covers transient network/server failures, permanent client errors, expired-session retry and attempt exhaustion. `AudioLinksTest.kt` covers discovery of unlinked recordings after a new store instance is created.
- Remaining P0-04 acceptance is real process-death/network-interruption testing, verifying staged-file persistence for imported content URIs, and confirming retry/cancellation behavior on target Android devices. P0-04 remains **Partial**.


### Wave 1 — P0-12 local crash/recovery marker implemented

- Added a local-only `recording_recovery.marker` marker containing only the active recording filename and start timestamp; it stores no audio or transcript content.
- The marker is written when recording starts, left intact if finalization throws or the process dies, cleared after normal stop, and used to prioritize the matching unlinked audio file in the recovery UI. The marker is cleared when the user selects that file for recovery.
- Added four unit tests for restart persistence, normal-stop clearing, tampered-path rejection and corrupt-marker quarantine. Android CI unit tests, lint, debug APK assembly and 16 KB native-library alignment have all passed with these tests included; physical-device force-stop/crash acceptance remains pending. No external crash SDK or telemetry provider is enabled.


### Wave 1 — P0-03 signed-upload contract aligned with Supabase behavior

- Verified the Whisper test project's `meeting-audio` bucket is private, limited to 50 MiB, and allows the configured audio MIME types.
- Supabase documents signed-upload URLs as having a fixed two-hour lifetime; the SDK does not expose a custom short expiry. Updated the acceptance to inspect the issued JWT `exp` claim, verify path binding, and perform a fresh upload rather than passing an unsupported `expiresIn` value.
- Added `supabase/config.toml` so the ephemeral Supabase stack creates the same private 50 MiB bucket and MIME allowlist as the test project; a local-only Storage API verification/provisioning script checks the result before HTTP acceptance. No hosted bucket or database was changed.
- A real post-expiry HTTP rejection still needs a two-hour soak; `scripts/accept_signed_upload_expiry_soak.py` now performs this against local Supabase only and refuses hosted URLs. No soak pass is claimed. The updated CI execution remains unverified.


### Phase 0 — P0-06 fail-closed API defaults across clients

- Android debug and release API defaults now use `https://api.example.invalid`; README documents explicit local/non-Vercel override and requires an approved HTTPS host before release.
- Web `.env.example` and iOS `Config/MeetingWorkspace.xcconfig` now use the same fail-closed placeholder. iOS setup docs point developers to the ignored `Config/Local.xcconfig` for a local/non-Vercel API.
- This removes all committed Vercel preview API defaults from Android, Web and iOS. No Vercel deployment or hosted API call was made. Local API connectivity and release-build acceptance remain pending; no production host has been approved.


### Wave 1 — P0-02 acceptance chunk-boundary hardening

- Updated `scripts/accept_live_chunk_pipeline.py` to merge a trailing audio fragment shorter than one second into the preceding chunk rather than silently skipping it.
- Added an explicit contiguous chunk-index check so the E2E acceptance fails if any expected chunk row is missing or out of order.
- Added six parameterized unit cases covering short recordings, exact boundaries, sub-second tails and multi-chunk recordings. The chunk-window cases were independently checked against their expected windows; the full repository CI execution is still pending.
- The authenticated Storage → GPU worker → Postgres → Android live/final transcript acceptance remains blocked on consent-cleared audio and the target local GPU worker. P0-02 remains Partial.
