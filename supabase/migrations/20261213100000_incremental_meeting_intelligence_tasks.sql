-- Durable incremental meeting-intelligence work queue.
-- Vercel/API owns scheduling and job state; the Local Agent only executes leased inference.
create table if not exists public.meeting_intelligence_tasks (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    task_type text not null check (task_type in ('extract', 'reconcile', 'finalize')),
    window_start_seconds integer not null default 0 check (window_start_seconds >= 0),
    window_end_seconds integer not null check (window_end_seconds >= window_start_seconds),
    transcript_revision text not null,
    idempotency_key text not null unique,
    status text not null default 'queued'
        check (status in ('queued', 'processing', 'succeeded', 'failed', 'cancelled')),
    result jsonb,
    error_code text,
    attempt_count integer not null default 0 check (attempt_count >= 0),
    max_attempts integer not null default 3 check (max_attempts between 1 and 10),
    available_at timestamptz not null default now(),
    locked_by text,
    locked_until timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    completed_at timestamptz,
    constraint meeting_intelligence_tasks_meeting_owner_fkey
        foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);

alter table public.meeting_intelligence_tasks enable row level security;
revoke all privileges on public.meeting_intelligence_tasks from public, anon, authenticated;
grant select, insert, update on public.meeting_intelligence_tasks to service_role;

create index if not exists meeting_intelligence_tasks_ready_idx
    on public.meeting_intelligence_tasks (available_at, created_at)
    where status = 'queued';
create index if not exists meeting_intelligence_tasks_expired_lease_idx
    on public.meeting_intelligence_tasks (locked_until)
    where status = 'processing';
create index if not exists meeting_intelligence_tasks_meeting_window_idx
    on public.meeting_intelligence_tasks (owner_id, meeting_id, task_type, window_end_seconds);

create or replace function public.enqueue_meeting_intelligence_task(
    p_owner_id uuid,
    p_meeting_id uuid,
    p_task_type text,
    p_window_start_seconds integer,
    p_window_end_seconds integer,
    p_transcript_revision text,
    p_idempotency_key text
)
returns setof public.meeting_intelligence_tasks
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_task_type not in ('extract', 'reconcile', 'finalize')
       or p_window_start_seconds < 0
       or p_window_end_seconds < p_window_start_seconds
       or nullif(trim(p_transcript_revision), '') is null
       or nullif(trim(p_idempotency_key), '') is null then
        raise exception 'Invalid meeting intelligence task request';
    end if;

    return query
    insert into public.meeting_intelligence_tasks (
        owner_id, meeting_id, task_type, window_start_seconds,
        window_end_seconds, transcript_revision, idempotency_key
    ) values (
        p_owner_id, p_meeting_id, p_task_type, p_window_start_seconds,
        p_window_end_seconds, p_transcript_revision, p_idempotency_key
    )
    on conflict (idempotency_key) do update
       set idempotency_key = excluded.idempotency_key
    returning *;
end;
$$;

create or replace function public.claim_meeting_intelligence_task(
    p_worker_id text,
    p_lease_seconds integer default 300
)
returns setof public.meeting_intelligence_tasks
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_worker_id is null or char_length(p_worker_id) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 30 and 3600 then
        raise exception 'Invalid meeting intelligence worker lease request';
    end if;

    update public.meeting_intelligence_tasks
       set status = 'failed', error_code = 'WORKER_LEASE_EXHAUSTED',
           completed_at = now(), updated_at = now(),
           locked_by = null, locked_until = null
     where status = 'processing' and locked_until < now()
       and attempt_count >= max_attempts;

    return query
    with candidate as (
        select id from public.meeting_intelligence_tasks
         where attempt_count < max_attempts
           and ((status = 'queued' and available_at <= now())
             or (status = 'processing' and locked_until < now()))
         order by available_at, created_at
         for update skip locked limit 1
    )
    update public.meeting_intelligence_tasks task
       set status = 'processing', attempt_count = task.attempt_count + 1,
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
      from candidate where task.id = candidate.id
    returning task.*;
end;
$$;

create or replace function public.renew_meeting_intelligence_task_lease(
    p_task_id uuid, p_worker_id text, p_lease_seconds integer default 300
)
returns setof public.meeting_intelligence_tasks
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_intelligence_tasks
       set locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
     where id = p_task_id and status = 'processing'
       and locked_by = p_worker_id and locked_until > now()
    returning *;
$$;

create or replace function public.complete_meeting_intelligence_task(
    p_task_id uuid, p_worker_id text, p_result jsonb
)
returns setof public.meeting_intelligence_tasks
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_intelligence_tasks
       set status = 'succeeded', result = p_result, error_code = null,
           completed_at = now(), updated_at = now(),
           locked_by = null, locked_until = null
     where id = p_task_id and status = 'processing'
       and locked_by = p_worker_id and locked_until > now()
    returning *;
$$;

create or replace function public.fail_meeting_intelligence_task(
    p_task_id uuid, p_worker_id text, p_error_code text,
    p_retryable boolean default true, p_retry_delay_seconds integer default 30
)
returns setof public.meeting_intelligence_tasks
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_intelligence_tasks
       set status = case when p_retryable and attempt_count < max_attempts
                         then 'queued' else 'failed' end,
           error_code = left(coalesce(p_error_code, 'MEETING_INTELLIGENCE_FAILED'), 100),
           available_at = case when p_retryable and attempt_count < max_attempts
                               then now() + make_interval(secs => greatest(0, least(p_retry_delay_seconds, 3600)))
                               else available_at end,
           completed_at = case when p_retryable and attempt_count < max_attempts
                               then null else now() end,
           updated_at = now(), locked_by = null, locked_until = null
     where id = p_task_id and status = 'processing'
       and locked_by = p_worker_id and locked_until > now()
    returning *;
$$;

revoke all on function public.enqueue_meeting_intelligence_task(uuid, uuid, text, integer, integer, text, text)
    from public, anon, authenticated;
revoke all on function public.claim_meeting_intelligence_task(text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_meeting_intelligence_task_lease(uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.complete_meeting_intelligence_task(uuid, text, jsonb)
    from public, anon, authenticated;
revoke all on function public.fail_meeting_intelligence_task(uuid, text, text, boolean, integer)
    from public, anon, authenticated;

grant execute on function public.enqueue_meeting_intelligence_task(uuid, uuid, text, integer, integer, text, text)
    to service_role;
grant execute on function public.claim_meeting_intelligence_task(text, integer) to service_role;
grant execute on function public.renew_meeting_intelligence_task_lease(uuid, text, integer)
    to service_role;
grant execute on function public.complete_meeting_intelligence_task(uuid, text, jsonb)
    to service_role;
grant execute on function public.fail_meeting_intelligence_task(uuid, text, text, boolean, integer)
    to service_role;
