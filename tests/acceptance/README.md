# Phase 0-5 functional acceptance and feature coverage index

This file documents the executable acceptance entry point for the Meeting Intelligence P0-P5 release candidate. The feature-to-test inventory is maintained in `docs/feature-wise-test-coverage-matrix.md`; the full scenario catalogue is `tests/acceptance/PHASE0_1_TEST_SUITE.md`. It is intentionally separate from deployment: it does not deploy to Vercel, alter schemas, or publish an APK.

## Run

From the API repository root:

```bash
python scripts/acceptance/run_phase0_4.py
```

The API test suite always runs. The Supabase database acceptance suite requires `psql` and `SUPABASE_DB_URL`, pointing to the approved non-production Whisper Supabase project. The SQL fixture starts a transaction and rolls back its fixtures.

To include the Android app checks, make the Android repository available on the same runner and set:

```bash
ANDROID_REPO=/path/to/voice-transcriber-android
```

The runner executes Android unit tests and, when an ADB emulator is already booted, `connectedDebugAndroidTest`. It does not launch or interact with a user's desktop emulator.

To include browser checks, set `WEB_REPO`. The web repository must expose an `npm run test:e2e` script; until that exists, the report marks browser E2E as blocked rather than pretending lint/build is functional coverage.

Use `--require-android` and/or `--require-web` in release acceptance so missing app-level coverage fails the run. The JSON report is written to `artifacts/phase0-4-acceptance.json`.

## Current coverage

| Phase | Executable coverage currently present |
|---|---|
| P0 – Foundation | Schema/table presence, RLS enabled, authenticated owner-policy presence; API regression suite |
| P1 – Meeting intelligence | Meeting, transcript and structured summary persistence; API regression suite |
| P2 – Workspace completeness | Folders, tags, bookmarks and human-note persistence; Android unit tests when configured |
| P3 – Conversational intelligence | Assistant job enqueue/claim/lease/completion, cited answer persistence; API regression suite |
| P4 – Executive memory | Entity, decision revision/stale-write/supersession, commitment ingestion/idempotency/review/carry-forward/closure evidence/audit and source-deletion behavior; API regression suite |\n| P5 – Agents and workflows | Workflow proposals, approvals, worker leases, retries, audit and integration control-plane tests; external side-effect/provider E2E remains a separate gate |

## Authored acceptance catalogue (not execution evidence)\n\nThe current catalogue contains 835 unique authored cases: P0 115, P1 160, P2 126, P3 105, P4 142 and P5 187. The feature-mapped expansion added 120 cases (20 per phase). These counts describe written scenarios only; they do not indicate automated or passing tests.\n\n## Known release gate gaps

The SQL acceptance test is a database-level functional test. It does not substitute for authenticated HTTP requests under two real user sessions. Android emulator instrumentation and Web browser E2E are separate gates and must be configured before declaring the entire cross-client P0-P4 journey accepted. In particular, recording/upload/transcription/notes, cross-client synchronization, live GPU worker execution, and UI-driven memory/commitment workflows must not be marked passed based only on SQL or unit tests.
