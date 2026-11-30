# Phase 0 database and security audit

**Audit date:** 30 November 2026  
**Supabase project:** Whisper (`nxkooahxizfbqgrsnvjd`)  
**Organization plan:** Free  
**Scope:** Read-only inspection of schema, migration history, role grants, RLS policies, Storage bucket configuration and Supabase security/performance advisors.

No schema, data, Auth settings, Storage configuration, migration history or project settings were changed during this audit.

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

Recommended source migration hardening is to use the init-plan form `(select auth.uid())` consistently in policy expressions, preserving the existing ownership and state constraints. This is a performance optimization, not evidence that the current owner checks are absent.

The applied migration history includes `20261127143152_hardened_live_transcription`, but the corresponding source migration was not found at the expected path in the reviewed API branch. Reconcile the applied migration with a checked-in source migration before making further changes.

### 5. Worker heartbeat migration is not applied

The API branch contains `supabase/migrations/20261130120000_p0_worker_heartbeats.sql`, but the applied migration history does not include it and `public.worker_heartbeats` does not exist in the Whisper database.

Therefore P0-07 cannot be considered database-integrated or complete. The migration must first be reviewed and applied to an explicitly approved non-production environment, followed by endpoint and cross-client acceptance. Do not apply it to the current Whisper database as part of this audit.

### 6. Auth leaked-password protection

Supabase Security Advisor reports leaked-password protection disabled.

Supabase's current documentation states that leaked-password protection is available on Pro and above. The BrandOS organization currently uses the Free plan. Do not upgrade the plan or incur costs to clear this warning. Record it as a plan-limited residual risk and revisit only if the project moves to an eligible plan.

### 7. Migration/source reconciliation

The database has applied migrations through Phase 6, including the live-transcription hardening migration. The repository should retain the exact source SQL for every applied migration. The worker-heartbeat migration is present in source but absent from the database. The live-transcription hardening migration is present in database history but was not located at its expected source path.

This is a migration-source reconciliation task, not a reason to replay migrations or alter the current database.

### 8. Data API exposure must be verified for newly created tables

Supabase announced that new tables in the `public` schema are no longer automatically exposed to the Data and GraphQL APIs; this behavior was enforced for all projects on 30 October 2026. The heartbeat repository uses the PostgREST endpoint `/rest/v1/worker_heartbeats`. When the heartbeat migration is tested in an approved non-production environment, explicitly verify that the table is exposed to the Data API for the server-side service-role integration. Keep client-role table grants revoked; schema exposure is not a reason to grant access to `anon` or `authenticated`.

Reference: [Supabase breaking change — tables not exposed to Data and GraphQL API automatically](https://supabase.com/changelog?types=breaking-change).

## Required follow-up work

| Priority | Work item | Acceptance evidence |
|---|---|---|
| P0 | Reconcile database migration history with checked-in migration files | Every applied migration has a matching reviewed source file; no accidental replay |
| P0 | Validate owner isolation for meetings, transcripts, jobs and Storage | Two-user negative/positive tests; no cross-owner read/write |
| P0 | Validate service-only queue access | Authenticated role denied; service role worker path succeeds |
| P0 | Validate signed upload lifecycle | Expired/invalid token rejected; wrong owner/path denied; private object cannot be anonymously read |
| P0 | Test live-session/chunk lifecycle and policy performance | Existing semantics preserved; advisor init-plan warnings addressed in a reviewed migration |
| P0 | Apply heartbeat migration only in an approved non-production environment | Table exists, PostgREST exposure verified for service-role API access, least-privilege grants verified, API endpoint and Android/Web/iOS acceptance pass |
| P1 | Review Auth leaked-password protection | Remains plan-limited on Free; no plan upgrade without explicit cost approval |

## Explicit non-actions

This audit did not:

- Apply a migration or execute DDL.
- Change RLS policies or table grants.
- Change Storage bucket settings or upload policies.
- Enable Auth settings or change the Supabase plan.
- Read transcript/audio contents or enumerate user identities.
- Deploy or trigger any Vercel build.

## Official guidance

- [Supabase Row Level Security](https://supabase.com/docs/guides/database/postgres/row-level-security)
- [Supabase Storage access control](https://supabase.com/docs/guides/storage/security/access-control)
- [Supabase password security and leaked-password protection](https://supabase.com/docs/guides/auth/password-security)
