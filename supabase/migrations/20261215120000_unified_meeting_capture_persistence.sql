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


-- Atomic, one-time OAuth state consumption prevents callback replay.
create or replace function public.consume_meeting_capture_oauth_state(p_state_hash text)
returns table(owner_id uuid, provider text, code_verifier text)
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
begin
    return query
    update public.meeting_capture_oauth_states s
       set used_at = now()
     where s.state_hash = p_state_hash
       and s.used_at is null
       and s.expires_at > now()
    returning s.owner_id, s.provider, s.code_verifier;
end;
$$;

revoke all on function public.consume_meeting_capture_oauth_state(text)
    from public, anon, authenticated;
grant execute on function public.consume_meeting_capture_oauth_state(text) to service_role;

-- Provider tokens are stored only in Vault; callers receive the secret reference, never token data.
create or replace function public.store_meeting_capture_credentials(
    p_owner_id uuid,
    p_provider text,
    p_external_account_id text,
    p_granted_scopes text[],
    p_metadata jsonb,
    p_access_token text,
    p_refresh_token text,
    p_expires_at bigint
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, vault
as $$
declare
    v_secret_id uuid;
    v_connection public.meeting_capture_connections%rowtype;
begin
    if p_provider not in ('google_meet', 'microsoft_teams', 'zoom')
       or p_owner_id is null
       or coalesce(trim(p_external_account_id), '') = ''
       or coalesce(length(p_access_token), 0) < 10
       or coalesce(length(p_refresh_token), 0) < 10 then
        raise exception 'Invalid meeting capture OAuth credential payload'
            using errcode = '22023';
    end if;

    -- Serialize reconnect/refresh for this provider account so concurrent callbacks
    -- cannot create competing Vault secrets for the same connection.
    perform pg_advisory_xact_lock(
        hashtextextended(
            p_owner_id::text || ':' || p_provider || ':' || p_external_account_id,
            0
        )
    );

    select credential_secret_id
      into v_secret_id
      from public.meeting_capture_connections
     where owner_id = p_owner_id
       and provider = p_provider
       and external_account_id = p_external_account_id
     for update;

    if v_secret_id is null then
        v_secret_id := vault.create_secret(
            jsonb_build_object(
                'access_token', p_access_token,
                'refresh_token', p_refresh_token,
                'expires_at', p_expires_at
            )::text,
            'mi-capture-' || p_provider || '-' || p_owner_id::text,
            'Meeting capture OAuth credentials; service-role access only'
        );
    else
        perform vault.update_secret(
            v_secret_id,
            jsonb_build_object(
                'access_token', p_access_token,
                'refresh_token', p_refresh_token,
                'expires_at', p_expires_at
            )::text,
            null,
            'Meeting capture OAuth credentials; service-role access only'
        );
    end if;

    insert into public.meeting_capture_connections (
        owner_id, provider, external_account_id, status, granted_scopes,
        credential_secret_id, metadata, connected_at, last_error_code, updated_at
    ) values (
        p_owner_id, p_provider, p_external_account_id, 'connected',
        coalesce(p_granted_scopes, array[]::text[]), v_secret_id,
        coalesce(p_metadata, '{}'::jsonb), now(), null, now()
    )
    on conflict (owner_id, provider, external_account_id)
    do update set
        status = 'connected',
        granted_scopes = excluded.granted_scopes,
        credential_secret_id = excluded.credential_secret_id,
        metadata = excluded.metadata,
        connected_at = now(),
        last_error_code = null,
        updated_at = now()
    returning * into v_connection;

    return jsonb_build_object(
        'connection_id', v_connection.id,
        'provider', v_connection.provider,
        'status', v_connection.status,
        'external_account_id', v_connection.external_account_id
    );
end;
$$;

revoke all on function public.store_meeting_capture_credentials(
    uuid, text, text, text[], jsonb, text, text, bigint
) from public, anon, authenticated;
grant execute on function public.store_meeting_capture_credentials(
    uuid, text, text, text[], jsonb, text, text, bigint
) to service_role;

create or replace function public.get_meeting_capture_credentials(
    p_owner_id uuid,
    p_connection_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, vault
as $$
declare
    v_connection public.meeting_capture_connections%rowtype;
    v_secret text;
begin
    if p_owner_id is null or p_connection_id is null then
        raise exception 'Owner and connection are required' using errcode = '22023';
    end if;

    select * into v_connection
      from public.meeting_capture_connections
     where id = p_connection_id
       and owner_id = p_owner_id
       and status = 'connected';

    if not found or v_connection.credential_secret_id is null then
        raise exception 'Meeting capture connection is unavailable' using errcode = 'P0002';
    end if;

    select decrypted_secret into v_secret
      from vault.decrypted_secrets
     where id = v_connection.credential_secret_id;

    if v_secret is null then
        raise exception 'Meeting capture credential secret is unavailable' using errcode = 'P0002';
    end if;

    return jsonb_build_object(
        'connection_id', v_connection.id,
        'provider', v_connection.provider,
        'external_account_id', v_connection.external_account_id,
        'granted_scopes', v_connection.granted_scopes,
        'metadata', v_connection.metadata,
        'credentials', v_secret::jsonb
    );
end;
$$;

revoke all on function public.get_meeting_capture_credentials(uuid, uuid)
    from public, anon, authenticated;
grant execute on function public.get_meeting_capture_credentials(uuid, uuid) to service_role;
