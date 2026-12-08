-- Add a lease-backed schedule for owner-scoped Google Calendar incremental sync.
-- The existing p5-workflow-worker cron invokes the Edge Function every minute.
-- OAuth credentials remain in Vault; this table stores only cursor and scheduling state.

alter table public.google_calendar_sync_state
    add column if not exists next_sync_at timestamptz not null default now(),
    add column if not exists lease_owner text,
    add column if not exists lease_until timestamptz,
    add column if not exists last_attempt_at timestamptz,
    add column if not exists last_error text;

create index if not exists google_calendar_sync_due_idx
    on public.google_calendar_sync_state(next_sync_at, lease_until);

create or replace function public.claim_due_google_calendar_syncs(
    p_worker_id text,
    p_limit integer default 5
)
returns table(owner_id uuid)
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
begin
    if p_worker_id is null or length(trim(p_worker_id)) < 3 then
        raise exception 'Worker ID is required' using errcode = '22023';
    end if;
    if p_limit is null or p_limit < 1 or p_limit > 20 then
        raise exception 'Batch limit must be between 1 and 20' using errcode = '22023';
    end if;

    insert into public.google_calendar_sync_state(owner_id)
    select distinct connection.owner_id
      from public.integration_connections connection
     where connection.provider = 'google_calendar'
       and connection.status = 'connected'
       and connection.granted_scopes @> array['https://www.googleapis.com/auth/calendar.events']::text[]
    on conflict (owner_id) do nothing;

    return query
    with due as (
        select state.owner_id
          from public.google_calendar_sync_state state
          join public.integration_connections connection
            on connection.owner_id = state.owner_id
           and connection.provider = 'google_calendar'
           and connection.status = 'connected'
           and connection.granted_scopes @> array['https://www.googleapis.com/auth/calendar.events']::text[]
         where state.next_sync_at <= now()
           and (state.lease_until is null or state.lease_until < now())
         order by state.next_sync_at, state.owner_id
         limit p_limit
         for update of state skip locked
    )
    update public.google_calendar_sync_state state
       set lease_owner = p_worker_id,
           lease_until = now() + interval '2 minutes',
           last_attempt_at = now(),
           last_error = null,
           updated_at = now()
      from due
     where state.owner_id = due.owner_id
    returning state.owner_id;
end;
$$;

revoke all on function public.claim_due_google_calendar_syncs(text, integer)
    from public, anon, authenticated;
grant execute on function public.claim_due_google_calendar_syncs(text, integer)
    to service_role;


-- Interactive API sync requests share the same lease as the scheduled worker.
create or replace function public.acquire_google_calendar_sync_lease(
    p_owner_id uuid,
    p_worker_id text
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_acquired boolean;
begin
    if p_owner_id is null or p_worker_id is null or length(trim(p_worker_id)) < 3 then
        raise exception 'Owner and worker ID are required' using errcode = '22023';
    end if;

    insert into public.google_calendar_sync_state(owner_id)
    values (p_owner_id)
    on conflict (owner_id) do nothing;

    update public.google_calendar_sync_state
       set lease_owner = p_worker_id,
           lease_until = now() + interval '5 minutes',
           last_attempt_at = now(),
           last_error = null,
           updated_at = now()
     where owner_id = p_owner_id
       and (lease_until is null or lease_until < now())
    returning true into v_acquired;

    return coalesce(v_acquired, false);
end;
$$;

create or replace function public.release_google_calendar_sync_lease(
    p_owner_id uuid,
    p_worker_id text
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_released boolean;
begin
    update public.google_calendar_sync_state
       set lease_owner = null,
           lease_until = null,
           updated_at = now()
     where owner_id = p_owner_id
       and lease_owner = p_worker_id
    returning true into v_released;

    return coalesce(v_released, false);
end;
$$;

revoke all on function public.acquire_google_calendar_sync_lease(uuid, text)
    from public, anon, authenticated;
revoke all on function public.release_google_calendar_sync_lease(uuid, text)
    from public, anon, authenticated;
grant execute on function public.acquire_google_calendar_sync_lease(uuid, text)
    to service_role;
grant execute on function public.release_google_calendar_sync_lease(uuid, text)
    to service_role;
