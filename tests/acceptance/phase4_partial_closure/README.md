# Phase 4 partial-closure database harness

Applies every migration to a local Postgres and drives the real API against it through PostgREST.
This is an acceptance harness, not part of `pytest` (nothing here is named `test_*.py`).

Requirements: Postgres 16 with pgvector, PostgREST 12.2.3, Python deps from `pyproject.toml`.
Hosted-only extensions are stubbed: create empty `pg_cron`, `pg_net` and `supabase_vault` extension
control files (`default_version = '1.0'`, empty `--1.0.sql`) in the Postgres extension directory.

1. `run.sh <db> supabase/migrations` creates the database, loads `shim.sql` (Supabase roles and
   schemas) and applies every migration in order, printing `ok`/`FAIL` per file.
2. `psql -d <db> -f behavior.sql` runs 37 SQL checks as `service_role`, `authenticated` (two users) and `anon`.
3. Start PostgREST (`db-schemas = "public"`, `db-anon-role = "anon"`, an HS256 `jwt-secret`) and `proxy.py`
   (maps `/rest/v1/*` to PostgREST, as Supabase does). Seed two users, a meeting, three decisions, two
   action items and one risk observation as in the Phase 4 status doc, then run `python e2e.py` (33 checks).

Paths, ports and the JWT secret are hard-coded for a throwaway local setup. This is not a Supabase project.
