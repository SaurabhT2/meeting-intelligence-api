# Cross-Phase Overlap Reconciliation Change List

**Review date:** 2026-11-29  
**Scope:** Incremental phase branches across Backend API, Web, Android and iOS.  
**Purpose:** Identify paths edited in more than one phase increment, select the consolidated implementation baseline, and record concrete reconciliation work before release validation.

## Executive decision

The phase branches form a linear ancestry chain in all four repositories. The current Phase 4–5 branch is therefore the consolidated code baseline; earlier phase commits are already ancestors of it. No earlier branch should be merged separately or copied wholesale over the final branch.

**Default selection rule:** retain the file at the current `feature/phase4-5-executive-memory-agents` head unless review or tests identify a regression. A repeated path is an overlap requiring review, not evidence of a Git merge conflict.

## Overlap inventory

The following 39 paths were changed in more than one successive phase increment.

### Backend API — 14 paths

| File | Recommended baseline | Reconciliation note |
|---|---|---|
| `.env.example` | Phase 4–5 head | Retain latest consolidated variable list; validate names against Settings and worker startup. |
| `.github/workflows/ci.yml` | Phase 4–5 head, with correction | **Fixed:** the worker artifact packaging conditions now also include `feature/phase4-5-executive-memory-agents`. CI still needs to run and confirm artifact output. |
| `README.md` | Phase 4–5 head | Retain latest setup and feature documentation; reconcile any stale deployment/branch references during release-doc review. |
| `app/core/config.py` | Phase 4–5 head | Retain combined Phase 2/3/4/5 settings; verify environment names/defaults against all worker constructors. |
| `app/jobs/supabase_repository.py` | Phase 4–5 head | Retain consolidated durable repository; regression-test owner scoping, job completion, notes retrieval and transcript provenance. |
| `app/main.py` | Phase 4–5 head | Retain complete router registration; verify route prefixes and OpenAPI contract tests. |
| `app/worker/meeting_notes.py` | Phase 4–5 head | Retain notes worker plus memory/commitment ingestion; test idempotency and recovery when downstream ingestion fails after notes completion. |
| `app/worker/runner.py` | Phase 4–5 head | Retain round-robin transcription/notes/assistant worker orchestration; test disabled and partially configured worker combinations. |
| `scripts/start-worker-wsl.sh` | Phase 4–5 head | Retain latest worker bootstrap; verify environment propagation and process shutdown. |
| `scripts/start-worker.ps1` | Phase 4–5 head | Retain latest Windows worker bootstrap; verify environment propagation and process shutdown. |
| `app/api/meeting_assistant.py` | Phase 4–5 head | Retain cross-meeting Q&A plus executive-memory/commitment evidence; test owner isolation and citation provenance. |
| `app/services/meeting_qa.py` | Phase 4–5 head | Retain grounded evidence ranking, citation validation and abstention; regression-test timestamp and source identifiers. |
| `app/worker/meeting_assistant.py` | Phase 4–5 head | Retain hybrid retrieval and lease handling; test lexical fallback and lost-lease behavior. |
| `tests/test_meeting_qa.py` | Phase 4–5 head | Retain combined Phase 3/4 tests; expand for cross-meeting memory evidence, contradictory sources and owner isolation. |

### Web — 6 paths

| File | Recommended baseline | Reconciliation note |
|---|---|---|
| `.env.example` | Phase 4–5 head | Retain latest configuration contract; verify parity with backend and Supabase project settings. |
| `.github/workflows/ci.yml` | Phase 4–5 head | Retain lint, typecheck, build and browser acceptance gates; verify the placeholder environment supports all build-time paths. |
| `package.json` | Phase 4–5 head | Retain consolidated scripts/dependencies; use lockfile-based installation in CI if the repository lockfile is authoritative. |
| `src/app/globals.css` | Phase 4–5 head | Retain latest consolidated styling; check responsive layouts across Home, Memory, Commitments and Integrations pages. |
| `src/app/page.tsx` | Phase 4–5 head | Retain combined Phase 2–5 workspace; run browser acceptance for upload, notes, Ask, My Actions and notification flows. |
| `src/lib/api.ts` | Phase 4–5 head | Retain unified API types/client; verify request/response shapes against current backend schemas. |

### Android — 13 paths

| File | Recommended baseline | Reconciliation note |
|---|---|---|
| `.github/workflows/android.yml` | Phase 4–5 head | Retain unit, emulator, lint, APK and 16 KB alignment gates; run on the exact consolidated SHA. |
| `README.md` | Phase 4–5 head | Retain latest setup instructions; reconcile API endpoint and release build instructions. |
| `app/build.gradle.kts` | Phase 4–5 head, with correction | **Fixed in branch:** debug and release now use the Vercel project's canonical domain `https://whisper-platform-api-saurabhtiwari.vercel.app`, with HTTPS validation and Gradle property overrides. Vercel currently reports the project as `live: false`; endpoint reachability must be verified after the planned deployment. |
| `app/src/main/java/com/saurabhtiwari/voicetranscriber/LocalMeetingStore.kt` | Phase 4–5 head | Retain consolidated local persistence; regression-test migration, update and deletion behavior. |
| `app/src/main/java/com/saurabhtiwari/voicetranscriber/MainActivity.kt` | Phase 4–5 head | Retain consolidated navigation and Phase 4 memory UI; run UI and navigation acceptance tests. |
| `app/src/main/java/com/saurabhtiwari/voicetranscriber/SpeakerTranscript.kt` | Phase 4–5 head | Retain latest transcript/speaker model; test parsing and serialization compatibility. |
| `app/src/main/java/com/saurabhtiwari/voicetranscriber/ViewModels.kt` | Phase 4–5 head | Retain consolidated state/actions/memory behavior; test session changes, cancellation and refresh races. |
| `app/src/main/java/com/saurabhtiwari/voicetranscriber/WorkspaceBackend.kt` | Phase 4–5 head | Retain consolidated authenticated API client; regression-test token refresh, owner scoping, error mapping and all Phase 4/5 endpoints. |
| `app/src/main/java/com/saurabhtiwari/voicetranscriber/WorkspaceServices.kt` | Phase 4–5 head | Retain latest service wiring; verify application-scoped lifecycle and dependency initialization. |
| `build.gradle.kts` | Phase 4–5 head | Retain current root Gradle configuration; verify wrapper/plugin compatibility in CI. |
| `docs/architecture.md` | Phase 4–5 head | Retain latest architecture; update any stale API endpoint or phase descriptions. |
| `docs/phase1-source-audit.md` | Phase 4–5 head | Retain cumulative audit history; ensure it does not describe superseded implementation as current. |
| `app/src/main/java/com/saurabhtiwari/voicetranscriber/WorkspaceModels.kt` | Phase 4–5 head | Retain combined workspace/memory models; test JSON parsing for null and optional fields. |

### iOS — 6 paths

| File | Recommended baseline | Reconciliation note |
|---|---|---|
| `App/Models.swift` | Phase 4–5 head | Retain consolidated API and Executive Memory models; validate snake_case decoding and optional-field compatibility. |
| `App/WorkspaceStore.swift` | Phase 4–5 head | Retain consolidated workspace, Ask and Memory state; test session restoration and offline/error behavior. |
| `Config/MeetingWorkspace.xcconfig` | Phase 4–5 head, with correction | **Fixed in branch:** API_BASE_URL now uses the canonical Vercel project domain `https://whisper-platform-api-saurabhtiwari.vercel.app`. The Vercel project is not yet marked live, so endpoint reachability remains a deployment gate. |
| `MeetingWorkspaceIOS.xcodeproj/project.pbxproj` | Phase 4–5 head, with correction | **Fixed in branch:** `MeetingWorkspace.xcconfig` now has its own PBXFileReference identifier (`F10000000000000000000016`); the ExecutiveMemoryView reference remains unchanged. Xcode project parsing/build validation is still required. |
| `Services/MeetingWorkspaceClient.swift` | Phase 4–5 head | Retain consolidated API client; test authentication refresh, decoding, owner-scoped calls and Phase 4 memory endpoints. |
| `Views/WorkspaceView.swift` | Phase 4–5 head | Retain consolidated workspace/Ask UI; validate navigation, source citation playback and state refresh. |

## Required reconciliation actions

| Priority | Action | Files | Exit evidence |
|---|---|---|---|
| P0 | Validate duplicate-ID correction | iOS `project.pbxproj` | **Code correction committed**; Xcode project parses and simulator build/tests pass. |
| P0 | Validate mobile API endpoint configuration | Android `app/build.gradle.kts`; iOS `MeetingWorkspace.xcconfig` | **Code correction committed** using the canonical Vercel project domain; verify the endpoint responds after deployment and test both debug/release configuration. |
| P1 | Validate backend worker artifact workflow | Backend `.github/workflows/ci.yml` | **Code correction committed**; CI packaging runs on the consolidated branch and produces the expected ZIP. |
| P1 | Run cross-phase regression suites | All overlapping source/test files | Backend, Web, Android and iOS checks pass on frozen consolidated SHAs. |
| P1 | Verify end-to-end integration | Backend + Web + mobile | Meeting → notes → memory/commitments → Ask/agent proposal → approval path succeeds with owner isolation. |

## Version-selection policy

1. Use the Phase 4–5 branch file as the default selected implementation for every path above.
2. Do not restore an earlier phase version wholesale. If a regression is found, make a targeted correction on top of the consolidated branch while preserving later-phase functionality.
3. Treat the four explicit correction items above as change-list entries, not as permission to deploy.
4. Record the exact commit SHA and test evidence for every correction.
5. Keep Vercel deployment activity separate from this reconciliation work; no web deployment is required to update this inventory.

## Review boundary

## Corrections committed on the consolidated branches

- iOS project file-reference ID correction: `e54ccaf2a291d359b8196f37d902de78d0d13f65`.
- Backend worker packaging branch condition: `0c519005714de21b42105f4be6888250444c109a`.
- Android API endpoint configuration: `b5d6a3a9d07847b1534f07814b13b3dd0cbdfc57`.
- iOS API endpoint configuration: `d158019c274f68583e7e3424158eb476d053c5c1`.

These are separate commits on the respective Phase 4–5 branches. No PR merge or Vercel deployment was performed. The Vercel project domain was confirmed from project metadata, but the project currently reports `live: false`; do not treat the endpoint as production-verified until deployment and health checks pass.

This document records the overlap inventory and code-review findings. It does not claim that all 39 files have passed runtime regression tests, that all migrations have been applied, or that the product is release-ready.


## CI validation snapshot — 2026-11-29

| Repository | Observed result after corrections | Interpretation / next action |
|---|---|---|
| Backend API | Ruff lint passed on commit `c1033602af8fb9487a53165ab06dbbefa0cfa558`; Ruff format check failed with 10 files needing formatting; Pytest was skipped because the format gate failed. | Format the 10 reported files, rerun Ruff checks, then run the full Pytest suite. |
| Backend → Web browser acceptance | Job completed successfully with checkout and browser steps skipped because `PHASE5_CROSS_REPO_TOKEN` is not configured/available to the workflow. | Add a read-only token with access to `whisper-platform-web` as the backend repository Actions secret `PHASE5_CROSS_REPO_TOKEN` to execute browser acceptance. |
| Android | Unit tests passed on the corrected Android commit; emulator acceptance was still running at the time of this snapshot. | Wait for emulator tests, lint, APK assembly and 16 KB alignment checks to finish. |
| iOS | GitHub Actions reported the corrected iOS build job as failed. The job log endpoint returned no retained log content, so the exact failing step could not be established from the available run evidence. | Inspect the iOS workflow run in GitHub Actions and resolve the first failing Xcode/syntax/project validation step; rerun simulator build. |
| Vercel API project | Project metadata lists the canonical domain but reports `live: false`. | Do not treat API health or production availability as verified until the planned deployment and an authenticated health check. |

**Important:** a green browser-acceptance *job* here means the job skipped by design; it does not mean browser tests passed. Likewise, Android unit-test success does not imply emulator, lint, APK or alignment gates have passed.
