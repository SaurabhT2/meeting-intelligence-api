-- Unified meeting capture: provider connections, canonical meeting mapping and artifact idempotency.
-- This migration is source-controlled only; it is not applied to any hosted database.

create table if not exists public.meeting_capture_connections (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (provider in ('google_meet', 'microsoft_teams', 'zoom')),
    external_account_id text not null check (char_length(external_account_id) between 1 and 500),
    status text not null default 'pending'
        check (status in ('pending', 'connected', 'expired', 'revoked', 'error')),
    granted_scopes text[] not null default '{}'::text[],
    credential_secret_id uuid,
    metadata jsonb not null default '{}'::jsonb,
    connected_at timestamptz,
    last_error_code text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (owner_id, provider, external_account_id),
    unique (id, owner_id)
);

create index if not exists meeting_capture_connections_owner_provider_idx
    on public.meeting_capture_connections(owner_id, provider, status);

alter table public.meeting_capture_connections enable row level security;
revoke all on public.meeting_capture_connections from public, anon, authenticated;
grant select (id, owner_id, provider, external_account_id, status, granted_scopes,
             metadata, connected_at, last_error_code, created_at, updated_at)
    on public.meeting_capture_connections to authenticated;
grant select, insert, update, delete on public.meeting_capture_connections to service_role;

create policy "Owners read meeting capture connection metadata"
    on public.meeting_capture_connections for select to authenticated
    using ((select auth.uid()) = owner_id);

create table if not exists public.external_meeting_links (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    connection_id uuid not null,
    meeting_id uuid not null,
    provider text not null check (provider in ('google_meet', 'microsoft_teams', 'zoom')),
    external_account_id text not null check (char_length(external_account_id) between 1 and 500),
    provider_meeting_id text not null check (char_length(provider_meeting_id) between 1 and 500),
    provider_occurrence_id text not null default '' check (char_length(provider_occurrence_id) <= 500),
    canonical_key text not null check (canonical_key ~ '^[a-f0-9]{64}$'),
    provider_title text,
    provider_started_at timestamptz,
    provider_ended_at timestamptz,
    provider_timezone text,
    last_discovered_at timestamptz not null default now(),
    provider_metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (connection_id, owner_id)
        references public.meeting_capture_connections(id, owner_id) on delete cascade,
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    unique (owner_id, provider, external_account_id, provider_meeting_id, provider_occurrence_id),
    unique (owner_id, canonical_key),
    unique (id, owner_id)
);

create index if not exists external_meeting_links_meeting_idx
    on public.external_meeting_links(owner_id, meeting_id);
create index if not exists external_meeting_links_provider_time_idx
    on public.external_meeting_links(owner_id, provider, provider_started_at desc);

alter table public.external_meeting_links enable row level security;
revoke all on public.external_meeting_links from public, anon, authenticated;
grant select on public.external_meeting_links to authenticated;
grant select, insert, update, delete on public.external_meeting_links to service_role;
create policy "Owners read their external meeting links"
    on public.external_meeting_links for select to authenticated
    using ((select auth.uid()) = owner_id);

create table if not exists public.meeting_capture_artifacts (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    external_meeting_link_id uuid not null,
    provider text not null check (provider in ('google_meet', 'microsoft_teams', 'zoom')),
    artifact_type text not null check (artifact_type in ('transcript', 'recording', 'attendance', 'chat')),
    provider_artifact_id text not null check (char_length(provider_artifact_id) between 1 and 500),
    content_sha256 text check (content_sha256 is null or content_sha256 ~ '^[a-fA-F0-9]{64}$'),
    source_uri text,
    status text not null default 'discovered'
        check (status in ('discovered', 'queued', 'processing', 'ingested', 'retryable_error', 'permanent_error', 'ignored')),
    attempt_count integer not null default 0 check (attempt_count >= 0),
    next_attempt_at timestamptz,
    last_error_code text,
    captured_at timestamptz,
    provider_metadata jsonb not null default '{}'::jsonb,
    ingested_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (external_meeting_link_id, owner_id)
        references public.external_meeting_links(id, owner_id) on delete cascade,
    unique (owner_id, provider, artifact_type, provider_artifact_id)
);

create index if not exists meeting_capture_artifacts_work_queue_idx
    on public.meeting_capture_artifacts(status, next_attempt_at, created_at)
    where status in ('discovered', 'queued', 'retryable_error');
create index if not exists meeting_capture_artifacts_meeting_idx
    on public.meeting_capture_artifacts(owner_id, external_meeting_link_id, created_at desc);

alter table public.meeting_capture_artifacts enable row level security;
revoke all on public.meeting_capture_artifacts from public, anon, authenticated;
grant select on public.meeting_capture_artifacts to authenticated;
grant select, insert, update, delete on public.meeting_capture_artifacts to service_role;
create policy "Owners read their meeting capture artifact ledger"
    on public.meeting_capture_artifacts for select to authenticated
    using ((select auth.uid()) = owner_id);

create table if not exists public.meeting_capture_oauth_states (
    state_hash text primary key check (char_length(state_hash) = 64),
    owner_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (provider in ('google_meet', 'microsoft_teams', 'zoom')),
    code_verifier text not null check (char_length(code_verifier) between 43 and 128),
    expires_at timestamptz not null,
    used_at timestamptz,
    created_at timestamptz not null default now()
);

create index if not exists meeting_capture_oauth_states_expiry_idx
    on public.meeting_capture_oauth_states(expires_at);
alter table public.meeting_capture_oauth_states enable row level security;
revoke all on public.meeting_capture_oauth_states from public, anon, authenticated;
grant select, insert, update, delete on public.meeting_capture_oauth_states to service_role;
