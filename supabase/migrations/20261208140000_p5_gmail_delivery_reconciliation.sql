-- P5-14: metadata-only Gmail delivery-failure reconciliation.
-- No message bodies are read or stored. The cursor and tracking rows are owner-scoped.

create table if not exists public.gmail_delivery_sync_state (
    owner_id uuid primary key references auth.users(id) on delete cascade,
    history_id text,
    page_token text,
    next_sync_at timestamptz not null default now(),
    last_sync_at timestamptz,
    last_error_code text,
    lease_owner text,
    lease_until timestamptz,
    updated_at timestamptz not null default now()
);

create index if not exists gmail_delivery_sync_due_idx
    on public.gmail_delivery_sync_state(next_sync_at, lease_until);

alter table public.gmail_delivery_sync_state enable row level security;
revoke all on public.gmail_delivery_sync_state from public, anon, authenticated;
grant select, insert, update, delete on public.gmail_delivery_sync_state to service_role;

create table if not exists public.gmail_delivery_tracking (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    action_id uuid not null references public.workflow_actions(id) on delete cascade,
    provider_message_id text not null,
    rfc_message_id text,
    recipient text not null,
    delivery_status text not null default 'sent_unconfirmed'
        check (delivery_status in ('sent_unconfirmed','bounce_notice_detected')),
    sent_at timestamptz not null default now(),
    bounce_message_id text,
    bounce_detected_at timestamptz,
    evidence jsonb not null default '{}'::jsonb,
    updated_at timestamptz not null default now(),
    unique(owner_id, action_id),
    unique(owner_id, provider_message_id)
);

create index if not exists gmail_delivery_tracking_rfc_idx
    on public.gmail_delivery_tracking(owner_id, rfc_message_id)
    where rfc_message_id is not null;

alter table public.gmail_delivery_tracking enable row level security;
revoke all on public.gmail_delivery_tracking from public, anon, authenticated;
grant select, insert, update, delete on public.gmail_delivery_tracking to service_role;

-- Extend the existing Vault-backed connection writer to retain only the two
-- approved Gmail scopes. Calendar permissions remain unchanged.
create or replace function public.store_google_workspace_credentials(
    p_owner_id uuid,
    p_external_account_id text,
    p_metadata jsonb,
    p_access_token text,
    p_refresh_token text,
    p_expires_at bigint,
    p_granted_scopes text[]
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, vault
as $$
declare
    v_secret_id uuid;
begin
    if p_owner_id is null
       or coalesce(trim(p_external_account_id),'') = ''
       or coalesce(length(p_access_token),0) < 10
       or coalesce(length(p_refresh_token),0) < 10 then
        raise exception 'Incomplete Google OAuth credential payload' using errcode='22023';
    end if;

    v_secret_id := vault.create_secret(
        jsonb_build_object(
            'access_token',p_access_token,
            'refresh_token',p_refresh_token,
            'expires_at',p_expires_at
        )::text,
        'meeting-intelligence-google-workspace-' || p_owner_id::text,
        'Owner-scoped Gmail and Google Calendar OAuth credentials'
    );

    insert into public.integration_connections(
        owner_id,provider,status,granted_scopes,external_account_id,
        credential_secret_id,metadata,connected_at,updated_at
    ) values
    (
        p_owner_id,'gmail','connected',
        array(
            select unnest(coalesce(p_granted_scopes,'{}'::text[]))
            intersect select unnest(array[
                'https://www.googleapis.com/auth/gmail.send',
                'https://www.googleapis.com/auth/gmail.metadata'
            ]::text[])
        ),
        p_external_account_id,v_secret_id,coalesce(p_metadata,'{}'::jsonb),now(),now()
    ),
    (
        p_owner_id,'google_calendar','connected',
        array(select unnest(coalesce(p_granted_scopes,'{}'::text[]))
              intersect select 'https://www.googleapis.com/auth/calendar.events'),
        p_external_account_id,v_secret_id,coalesce(p_metadata,'{}'::jsonb),now(),now()
    )
    on conflict(owner_id,provider,external_account_id)
    do update set
        status='connected',
        granted_scopes=excluded.granted_scopes,
        credential_secret_id=excluded.credential_secret_id,
        metadata=excluded.metadata,
        connected_at=now(),
        updated_at=now();

    insert into public.gmail_delivery_sync_state(owner_id)
    values (p_owner_id)
    on conflict(owner_id) do nothing;

    return jsonb_build_object(
        'status','connected',
        'providers',jsonb_build_array('gmail','google_calendar'),
        'external_account_id',p_external_account_id
    );
end;
$$;

revoke all on function public.store_google_workspace_credentials(
    uuid,text,jsonb,text,text,bigint,text[]
) from public,anon,authenticated;
grant execute on function public.store_google_workspace_credentials(
    uuid,text,jsonb,text,text,bigint,text[]
) to service_role;

create or replace function public.claim_gmail_delivery_sync(p_worker_id text)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_state public.gmail_delivery_sync_state%rowtype;
begin
    if p_worker_id is null or length(trim(p_worker_id)) < 3 then
        raise exception 'Worker ID is required' using errcode='22023';
    end if;

    insert into public.gmail_delivery_sync_state(owner_id)
    select c.owner_id
      from public.integration_connections c
     where c.provider='gmail'
       and c.status='connected'
       and 'https://www.googleapis.com/auth/gmail.metadata'=any(c.granted_scopes)
    on conflict(owner_id) do nothing;

    select s.* into v_state
      from public.gmail_delivery_sync_state s
      join public.integration_connections c
        on c.owner_id=s.owner_id
       and c.provider='gmail'
       and c.status='connected'
       and 'https://www.googleapis.com/auth/gmail.metadata'=any(c.granted_scopes)
     where s.next_sync_at<=now()
       and (s.lease_until is null or s.lease_until<now())
     order by s.next_sync_at asc, s.owner_id asc
     for update of s skip locked
     limit 1;

    if not found then
        return null;
    end if;

    update public.gmail_delivery_sync_state
       set lease_owner=p_worker_id,
           lease_until=now()+interval '2 minutes',
           updated_at=now()
     where owner_id=v_state.owner_id
     returning * into v_state;

    return jsonb_build_object(
        'owner_id',v_state.owner_id,
        'history_id',v_state.history_id,
        'page_token',v_state.page_token
    );
end;
$$;

revoke all on function public.claim_gmail_delivery_sync(text)
    from public,anon,authenticated;
grant execute on function public.claim_gmail_delivery_sync(text) to service_role;

create or replace function public.complete_gmail_delivery_sync(
    p_owner_id uuid,
    p_worker_id text,
    p_history_id text,
    p_page_token text,
    p_error_code text default null
) returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
begin
    update public.gmail_delivery_sync_state
       set history_id=coalesce(p_history_id,history_id),
           page_token=p_page_token,
           next_sync_at=case
               when p_page_token is null then now()+interval '5 minutes'
               else now()
           end,
           last_sync_at=now(),
           last_error_code=p_error_code,
           lease_owner=null,
           lease_until=null,
           updated_at=now()
     where owner_id=p_owner_id
       and lease_owner=p_worker_id;

    return found;
end;
$$;

revoke all on function public.complete_gmail_delivery_sync(uuid,text,text,text,text)
    from public,anon,authenticated;
grant execute on function public.complete_gmail_delivery_sync(uuid,text,text,text,text)
    to service_role;
