# Phase 0-4 functional acceptance

This is the executable acceptance entry point for the Meeting Intelligence P0-P4 release candidate. It is intentionally separate from deployment: it does not deploy to Vercel, alter schemas, or publish an APK.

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
| P4 – Executive memory | Entity, decision revision/stale-write/supersession, commitment ingestion/idempotency/review/carry-forward/closure evidence/audit and source-deletion behavior; API regression suite |

## Known release gate gaps

The SQL acceptance test is a database-level functional test. It does not substitute for authenticated HTTP requests under two real user sessions. Android emulator instrumentation and Web browser E2E are separate gates and must be configured before declaring the entire cross-client P0-P4 journey accepted. In particular, recording/upload/transcription/notes, cross-client synchronization, live GPU worker execution, and UI-driven memory/commitment workflows must not be marked passed based only on SQL or unit tests.
