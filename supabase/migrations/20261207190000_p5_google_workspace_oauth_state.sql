-- Google Workspace OAuth state and least-privilege token retrieval.
-- OAuth credentials remain in Supabase Vault; only state hashes and secret references are stored here.

create table if not exists public.integration_oauth_states (
    state_hash text primary key check (char_length(state_hash) = 64),
    owner_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (provider in ('gmail','google_calendar')),
    code_verifier text not null check (char_length(code_verifier) between 43 and 128),
    expires_at timestamptz not null,
    used_at timestamptz,
    created_at timestamptz not null default now()
);

create index if not exists integration_oauth_states_expiry_idx
    on public.integration_oauth_states(expires_at);

alter table public.integration_oauth_states enable row level security;
revoke all on public.integration_oauth_states from public, anon, authenticated;
grant select, insert, update, delete on public.integration_oauth_states to service_role;

create or replace function public.get_integration_oauth_credentials(
    p_owner_id uuid,
    p_provider text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, vault
as $$
declare
    v_connection public.integration_connections%rowtype;
    v_secret text;
begin
    if p_owner_id is null or p_provider not in ('gmail','google_calendar') then
        raise exception 'Invalid integration lookup' using errcode='22023';
    end if;

    select * into v_connection
      from public.integration_connections
     where owner_id=p_owner_id
       and provider=p_provider
       and status='connected'
     order by updated_at desc
     limit 1;

    if not found or v_connection.credential_secret_id is null then
        raise exception 'Google integration is not connected' using errcode='P0002';
    end if;

    select decrypted_secret into v_secret
      from vault.decrypted_secrets
     where id=v_connection.credential_secret_id;

    if v_secret is null then
        raise exception 'Integration credential secret is unavailable' using errcode='P0002';
    end if;

    return jsonb_build_object(
        'connection_id',v_connection.id,
        'provider',v_connection.provider,
        'external_account_id',v_connection.external_account_id,
        'granted_scopes',v_connection.granted_scopes,
        'metadata',v_connection.metadata,
        'credentials',v_secret::jsonb
    );
end;
$$;

revoke all on function public.get_integration_oauth_credentials(uuid,text)
    from public, anon, authenticated;
grant execute on function public.get_integration_oauth_credentials(uuid,text)
    to service_role;
