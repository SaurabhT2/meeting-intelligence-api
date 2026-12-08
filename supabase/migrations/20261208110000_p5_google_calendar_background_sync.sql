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
         for update of state skip locked
         limit p_limit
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
