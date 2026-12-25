-- Durable, billing-scope-wide Pub/Sub circuit-breaker state.
-- The seeded scope is intentionally UNKNOWN until a verified billing-account meter is installed.
create table if not exists public.pubsub_quota_control (
    scope_key text primary key,
    month_key text not null,
    state text not null default 'UNKNOWN'
        check (state in ('NORMAL','WARNING','TRIPPED','UNKNOWN','RESET_PENDING')),
    observed_bytes bigint,
    in_flight_reserve_bytes bigint not null default 0 check (in_flight_reserve_bytes >= 0),
    effective_bytes bigint,
    allowance_bytes bigint not null default 10737418240,
    threshold_bytes bigint not null default 9126805504,
    source_name text,
    observed_at timestamptz,
    scope_complete boolean not null default false,
    reconciled boolean not null default false,
    trip_reason text,
    tripped_at timestamptz,
    last_reconciled_at timestamptz,
    updated_at timestamptz not null default now(),
    check (observed_bytes is null or observed_bytes >= 0)
);

alter table public.pubsub_quota_control enable row level security;
revoke all on public.pubsub_quota_control from anon, authenticated;
grant select, insert, update, delete on public.pubsub_quota_control to service_role;

insert into public.pubsub_quota_control
    (scope_key, month_key, state, trip_reason)
values
    ('unverified-billing-scope', to_char(now() at time zone 'UTC', 'YYYY-MM'), 'UNKNOWN',
     'billing_account_meter_not_configured')
on conflict (scope_key) do nothing;

create or replace function public.get_pubsub_quota_gate()
returns table (
    state text,
    month_key text,
    effective_bytes bigint,
    threshold_bytes bigint,
    observed_at timestamptz,
    source_name text,
    scope_complete boolean,
    reconciled boolean,
    trip_reason text
)
language sql
security definer
set search_path = public, pg_temp
as $$
    with eligible_scopes as (
        select q.*
        from public.pubsub_quota_control q
        where q.scope_key <> 'unverified-billing-scope'
          and q.month_key = to_char(now() at time zone 'UTC', 'YYYY-MM')
          and q.state in ('NORMAL','WARNING')
          and q.scope_complete
          and q.reconciled
          and q.observed_at >= now() - interval '15 minutes'
    ),
    scope_count as (
        select count(*) as total
        from public.pubsub_quota_control q
        where q.scope_key <> 'unverified-billing-scope'
          and q.month_key = to_char(now() at time zone 'UTC', 'YYYY-MM')
    )
    select q.state, q.month_key, q.effective_bytes, q.threshold_bytes,
           q.observed_at, q.source_name, q.scope_complete, q.reconciled, q.trip_reason
    from eligible_scopes q
    cross join scope_count s
    where s.total = 1
    limit 1;
$$;

revoke all on function public.get_pubsub_quota_gate() from public, anon, authenticated;
grant execute on function public.get_pubsub_quota_gate() to service_role;

-- This writer is reserved for a future verified backend meter. It deliberately
-- refuses incomplete or unreconciled snapshots and makes trip state monotonic.
create or replace function public.record_pubsub_quota_snapshot(
    p_scope_key text,
    p_month_key text,
    p_observed_bytes bigint,
    p_in_flight_reserve_bytes bigint,
    p_observed_at timestamptz,
    p_source_name text,
    p_scope_complete boolean,
    p_reconciled boolean
)
returns text
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v_effective bigint;
    v_state text;
    v_reason text;
begin
    if p_scope_key is null or length(trim(p_scope_key)) = 0
       or p_month_key <> to_char(now() at time zone 'UTC', 'YYYY-MM')
       or p_observed_bytes is null or p_observed_bytes < 0
       or p_in_flight_reserve_bytes is null or p_in_flight_reserve_bytes < 0
       or p_observed_at is null or p_observed_at > now()
       or p_observed_at < now() - interval '15 minutes'
       or coalesce(p_source_name, '') = ''
       or not coalesce(p_scope_complete, false)
       or not coalesce(p_reconciled, false) then
        raise exception 'Pub/Sub quota snapshot is invalid, stale, or incomplete';
    end if;

    v_effective := p_observed_bytes + p_in_flight_reserve_bytes;
    v_state := case
        when v_effective >= 9126805504 then 'TRIPPED'
        when v_effective >= 7516192768 then 'WARNING'
        else 'NORMAL'
    end;
    v_reason := case when v_state = 'TRIPPED'
        then '85_percent_threshold_reached' else null end;

    insert into public.pubsub_quota_control (
        scope_key, month_key, state, observed_bytes, in_flight_reserve_bytes,
        effective_bytes, source_name, observed_at, scope_complete, reconciled,
        trip_reason, tripped_at, last_reconciled_at, updated_at
    ) values (
        p_scope_key, p_month_key, v_state, p_observed_bytes, p_in_flight_reserve_bytes,
        v_effective, p_source_name, p_observed_at, true, true, v_reason,
        case when v_state = 'TRIPPED' then now() else null end, now(), now()
    )
    on conflict (scope_key) do update set
        month_key = excluded.month_key,
        state = case
            when public.pubsub_quota_control.month_key = excluded.month_key
             and public.pubsub_quota_control.state = 'TRIPPED' then 'TRIPPED'
            else excluded.state end,
        observed_bytes = excluded.observed_bytes,
        in_flight_reserve_bytes = excluded.in_flight_reserve_bytes,
        effective_bytes = excluded.effective_bytes,
        source_name = excluded.source_name,
        observed_at = excluded.observed_at,
        scope_complete = excluded.scope_complete,
        reconciled = excluded.reconciled,
        trip_reason = case
            when public.pubsub_quota_control.state = 'TRIPPED'
             and public.pubsub_quota_control.month_key = excluded.month_key
                then public.pubsub_quota_control.trip_reason
            else excluded.trip_reason end,
        tripped_at = case
            when public.pubsub_quota_control.state = 'TRIPPED'
             and public.pubsub_quota_control.month_key = excluded.month_key
                then public.pubsub_quota_control.tripped_at
            else excluded.tripped_at end,
        last_reconciled_at = now(),
        updated_at = now();

    return v_state;
end;
$$;

revoke all on function public.record_pubsub_quota_snapshot(text,text,bigint,bigint,timestamptz,text,boolean,boolean)
    from public, anon, authenticated;
grant execute on function public.record_pubsub_quota_snapshot(text,text,bigint,bigint,timestamptz,text,boolean,boolean)
    to service_role;
