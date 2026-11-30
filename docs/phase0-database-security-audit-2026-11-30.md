# Phase 0 database and security audit

**Audit date:** 30 November 2026  
**Supabase project:** Whisper (`nxkooahxizfbqgrsnvjd`)  
**Organization plan:** Free  
**Scope:** Schema, migration history, role grants, RLS policies, Storage bucket configuration and Supabase security/performance advisors. Initial inspection was read-only; two reviewed DDL migrations were subsequently applied to this test-data project.

## Executive result

The current database foundation has several sound controls already in place:

- All inspected `public` tables have RLS enabled.
- The `anon` role has no table-level SELECT or INSERT privileges on the inspected public tables.
- User-facing meeting, transcript and transcription-job tables use owner-scoped RLS policies.
- The audio bucket is private and has a 50 MiB object-size limit with an explicit audio/video MIME allowlist.
- Worker queue tables that have no RLS policies are not exposed to `authenticated`; their table privileges are granted to `service_role` only. This is an intentional server-only access pattern, not an instruction to add broad client policies.

The audit also identified source-of-truth and release blockers that must be resolved before Phase 0 can be signed off.

## Findings

### 1. Owner-scoped application tables

RLS is enabled on all inspected `public` tables. The following core tables have owner-scoped policies:

- `meetings`
- `transcripts`
- `meeting_artifacts`
- `transcription_jobs`

Their owner policies compare the authenticated JWT subject to `owner_id` and apply the same ownership check in both `USING` and `WITH CHECK`.

No `anon` SELECT or INSERT table privileges were found across the inspected public tables.

### 2. Server-only queue tables — no policy is intentional

Supabase Security Advisor reports RLS enabled with no policies on:

- `meeting_notes_jobs`
- `meeting_assistant_jobs`
- `meeting_assistant_chunks`

The role-grant audit confirms:

- `authenticated` has no SELECT, INSERT or UPDATE privilege on these tables.
- `service_role` has the required queue/data privileges.

These tables are intended for trusted backend workers. Do not add authenticated policies merely to clear the advisor notice. Preserve the service-role-only model and add regression checks that authenticated clients cannot access these tables.

### 3. Private audio Storage bucket

The `meeting-audio` bucket is configured as:

- Private (`public = false`)
- Maximum object size: 52,428,800 bytes (50 MiB)
- Explicit audio MIME allowlist, including `video/mp4` for browser MP4 containers

The only current `storage.objects` policy found is an authenticated INSERT policy scoped to the `meeting-audio` bucket and the `live/{auth.uid()}/...` object path used for live chunks. No authenticated SELECT, UPDATE or DELETE policy was found for Storage objects.

The shared upload flow is server-mediated through short-lived signed upload URLs. Preserve this boundary; do not add broad authenticated object policies or make the bucket public.

### 4. Live transcription RLS performance

Supabase Performance Advisor flags five policies across `live_sessions` and `live_chunks` because they evaluate `auth.uid()` per row.

Migration `20261130062909_p0_live_transcription_rls_initplan` has now changed all five affected policies to the init-plan form `(select auth.uid())`. A post-migration policy inspection confirmed that owner, status, state, chunk metadata and audio object-path predicates are preserved. Performance Advisor no longer reports `auth_rls_initplan`.

The source file `supabase/migrations/20261127143152_hardened_live_transcription.sql` has now been reconstructed from the applied database's table columns, constraints, indexes, RLS policies, grants and function definitions. The file explicitly labels itself as a reconstruction, not byte-for-byte recovery of the original SQL editor script. It must be validated on a clean disposable database before being treated as a canonical bootstrap artifact.

### 5. Worker heartbeat migration applied to test-data project

The user confirmed that the existing Whisper project contains test data and authorized its use instead of creating a paid development branch. Migration `20261130062847_p0_07_worker_heartbeats` has been applied. `public.worker_heartbeats` exists with RLS enabled and no client policies. `anon` and `authenticated` have no table privileges; `service_role` has SELECT/INSERT/UPDATE/DELETE. The table is currently empty, as expected before a worker publishes its first heartbeat.

The matching source is checked in as `supabase/migrations/20261130062847_p0_07_worker_heartbeats.sql`. P0-07 remains Partial until the API's service-role PostgREST write/read, heartbeat freshness, and Android/Web/iOS acceptance pass.

### 6. Auth leaked-password protection

Supabase Security Advisor reports leaked-password protection disabled.

Supabase's current documentation states that leaked-password protection is available on Pro and above. The BrandOS organization currently uses the Free plan. Do not upgrade the plan or incur costs to clear this warning. Record it as a plan-limited residual risk and revisit only if the project moves to an eligible plan.

### 7. Migration/source reconciliation

The database has applied migrations through Phase 6, including the live-transcription hardening migration. The repository should retain the exact source SQL for every applied migration. The worker-heartbeat migration is present in source but absent from the database. The live-transcription hardening migration is present in database history but was not located at its expected source path.

This is a migration-source reconciliation task, not a reason to replay migrations or alter the current database.

### 8. Data API exposure and least-privilege grants

Supabase announced that new tables in the `public` schema are no longer automatically exposed to the Data and GraphQL APIs; this behavior was enforced for all projects on 30 October 2026. The heartbeat migration explicitly grants table CRUD only to `service_role` and revokes all privileges from `anon` and `authenticated`, satisfying the database privilege requirement for a server-side Data API client. The actual API adapter request to `/rest/v1/worker_heartbeats` remains to be tested end-to-end.

Reference: [Supabase breaking change — tables not exposed to Data and GraphQL API automatically](https://supabase.com/changelog?types=breaking-change).

## Required follow-up work

| Priority | Work item | Acceptance evidence |
|---|---|---|
| P0 | Reconcile database migration history with checked-in migration files | Every applied migration has a matching reviewed source file; no accidental replay |
| P0 | Validate owner isolation for meetings, transcripts, jobs and Storage | Two-user negative/positive tests; no cross-owner read/write |
| P0 | Validate service-only queue access | Authenticated role denied; service role worker path succeeds |
| P0 | Validate signed upload lifecycle | Expired/invalid token rejected; wrong owner/path denied; private object cannot be anonymously read |
| P0 | Test live-session/chunk lifecycle and policy performance | Existing semantics preserved; init-plan warnings remediated; run live-session/chunk integration tests |
| P0 | Validate heartbeat integration in the existing test-data project | Table and migration source reconciled; least-privilege grants verified; API PostgREST endpoint and Android/Web/iOS acceptance pass |
| P1 | Review Auth leaked-password protection | Remains plan-limited on Free; no plan upgrade without explicit cost approval |

## Additional non-destructive authorization tests

- Two synthetic Auth users and two synthetic meeting rows were created inside a single transaction, then tested under the `authenticated` role with distinct JWT subjects. Each user could read their own meeting (`1` row); cross-owner reads returned `0`; a cross-owner insert was blocked by RLS. The transaction was rolled back, so no test users or meeting rows remain.
- A second transaction tested the `meeting-audio` Storage insert policy. The caller's own `live/{uid}/...` path was allowed; a different user's path was blocked; authenticated SELECT of the object returned `0`. The transaction was rolled back, so no Storage object rows remain.
- Verified `meeting_notes_jobs`, `meeting_assistant_jobs` and `meeting_assistant_chunks`: `authenticated` has no SELECT/INSERT/UPDATE privilege, while `service_role` has the required privileges. Preserve these tables as service-only queues.
- Additional live-session tests confirmed the authenticated owner can create a recording session and insert a correctly scoped chunk, can transition the session from recording to closed, and cannot update the closed session afterward. A second user cannot read the first user's live session or insert a chunk into that session. All synthetic users, sessions and chunks were created in a transaction and rolled back.
- These are SQL/RLS policy tests, not a complete signed-URL HTTP lifecycle test. Expired-token rejection, wrong-owner signed URL attempts and actual Storage byte upload/download still require API-level integration testing.

## Changes applied after initial audit

- Applied `20261130062847_p0_07_worker_heartbeats` to create the server-managed heartbeat table with RLS and service_role-only CRUD.
- Applied `20261130062909_p0_live_transcription_rls_initplan` to optimize the five live-transcription RLS policies without changing their authorization predicates.
- Verified the heartbeat table exists, RLS is enabled, anon/authenticated have no table privileges, and service_role has CRUD.
- Verified all five live-transcription policies retain their ownership and lifecycle checks; the `auth_rls_initplan` advisor warning is cleared.

## Explicit non-actions

This audit and follow-up did not:

- Read transcript/audio contents or enumerate user identities.
- Change Storage bucket settings or upload policies.
- Enable Auth settings or change the Supabase plan.
- Change Storage bucket settings or upload policies.
- Enable Auth settings or change the Supabase plan.
- Read transcript/audio contents or enumerate user identities.
- Deploy or trigger any Vercel build.

## Official guidance

- [Supabase Row Level Security](https://supabase.com/docs/guides/database/postgres/row-level-security)
- [Supabase Storage access control](https://supabase.com/docs/guides/storage/security/access-control)
- [Supabase password security and leaked-password protection](https://supabase.com/docs/guides/auth/password-security)
