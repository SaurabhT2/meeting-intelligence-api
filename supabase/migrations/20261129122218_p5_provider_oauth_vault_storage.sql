-- Reconstructed from the applied Whisper database catalog on 30 November 2026.
-- This restores the applied migration's observable schema, grants, policy and function.
-- It is not claimed to be byte-for-byte identical to the original migration source.

create extension if not exists supabase_vault with schema vault;

create table if not exists public.integration_connections (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (
        provider in (
            'google_calendar', 'microsoft_calendar', 'gmail', 'microsoft_outlook',
            'notion', 'asana', 'trello', 'jira', 'hubspot', 'salesforce',
            'webhook', 'mcp'
        )
    ),
    status text not null default 'pending'
        check (status in ('pending', 'connected', 'expired', 'revoked', 'error')),
    granted_scopes text[] not null default '{}'::text[],
    external_account_id text,
    credential_secret_id uuid,
    metadata jsonb not null default '{}'::jsonb,
    connected_at timestamptz,
    updated_at timestamptz not null default now(),
    constraint integration_connections_owner_provider_account_key
        unique (owner_id, provider, external_account_id)
);

create index if not exists integration_connections_owner_provider_idx
    on public.integration_connections(owner_id, provider, status);

alter table public.integration_connections enable row level security;

drop policy if exists "Owners manage integrations" on public.integration_connections;
create policy "Owners manage integrations"
    on public.integration_connections for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

revoke all on table public.integration_connections from public, anon, authenticated;
grant select on table public.integration_connections to authenticated;
grant select, insert, update, delete on table public.integration_connections to service_role;

create or replace function public.store_integration_oauth_credentials(
    p_owner_id uuid,
    p_provider text,
    p_external_account_id text,
    p_granted_scopes text[],
    p_metadata jsonb,
    p_access_token text,
    p_refresh_token text,
    p_expires_at bigint
)
returns jsonb
language plpgsql
set search_path to ''
as $function$
declare
    v_secret_id uuid;
    v_connection public.integration_connections%rowtype;
begin
    if p_provider not in ('google_calendar', 'gmail', 'asana', 'hubspot') then
        raise exception 'Unsupported integration provider'
            using errcode = '22023';
    end if;

    if p_owner_id is null
       or coalesce(trim(p_external_account_id), '') = ''
       or coalesce(length(p_access_token), 0) < 10 then
        raise exception 'Incomplete OAuth credential payload'
            using errcode = '22023';
    end if;

    v_secret_id := vault.create_secret(
        jsonb_build_object(
            'access_token', p_access_token,
            'refresh_token', p_refresh_token,
            'expires_at', p_expires_at
        )::text,
        'meeting-intelligence-' || p_provider || '-' || p_owner_id::text,
        'Owner-scoped OAuth credentials; never expose to clients'
    );

    insert into public.integration_connections (
        owner_id, provider, status, granted_scopes, external_account_id,
        credential_secret_id, metadata, connected_at, updated_at
    )
    values (
        p_owner_id, p_provider, 'connected',
        coalesce(p_granted_scopes, array[]::text[]),
        p_external_account_id, v_secret_id,
        coalesce(p_metadata, '{}'::jsonb), now(), now()
    )
    on conflict (owner_id, provider, external_account_id)
    do update set
        status = 'connected',
        granted_scopes = excluded.granted_scopes,
        credential_secret_id = excluded.credential_secret_id,
        metadata = excluded.metadata,
        connected_at = now(),
        updated_at = now()
    returning * into v_connection;

    return jsonb_build_object(
        'id', v_connection.id,
        'provider', v_connection.provider,
        'status', v_connection.status
    );
end;
$function$;

revoke all on function public.store_integration_oauth_credentials(
    uuid, text, text, text[], jsonb, text, text, bigint
) from public, anon, authenticated;
grant execute on function public.store_integration_oauth_credentials(
    uuid, text, text, text[], jsonb, text, text, bigint
) to service_role;
