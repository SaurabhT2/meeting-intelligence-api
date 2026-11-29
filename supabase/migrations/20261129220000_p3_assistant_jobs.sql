-- Phase 3: durable assistant inference queue for the private local GPU worker.
-- Additive only. Applying this migration to production requires separate approval.

create table if not exists public.meeting_assistant_jobs (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_ids uuid[] not null check (cardinality(meeting_ids) between 1 and 20),
    question text not null check (char_length(btrim(question)) between 3 and 4000),
    requested_model text,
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
    completed_at timestamptz
);

create index if not exists meeting_assistant_jobs_ready_idx
    on public.meeting_assistant_jobs (available_at, created_at)
    where status = 'queued';
create index if not exists meeting_assistant_jobs_owner_created_idx
    on public.meeting_assistant_jobs (owner_id, created_at desc);

alter table public.meeting_assistant_jobs enable row level security;
revoke all privileges on public.meeting_assistant_jobs from public, anon, authenticated;
grant select, insert, update, delete on public.meeting_assistant_jobs to service_role;

create or replace function public.enqueue_meeting_assistant_job(
    p_owner_id uuid,
    p_meeting_ids uuid[],
    p_question text,
    p_requested_model text default null
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_job public.meeting_assistant_jobs%rowtype;
    v_count integer;
begin
    if p_owner_id is null
       or p_meeting_ids is null
       or cardinality(p_meeting_ids) not between 1 and 20
       or char_length(btrim(coalesce(p_question, ''))) not between 3 and 4000 then
        raise exception 'Invalid meeting assistant job payload';
    end if;

    select count(distinct meeting_id) into v_count
      from unnest(p_meeting_ids) as ids(meeting_id);
    if v_count <> cardinality(p_meeting_ids) then
        raise exception 'Duplicate meeting identifiers are not allowed';
    end if;

    select count(*) into v_count
      from public.meetings
     where owner_id = p_owner_id
       and id = any(p_meeting_ids);
    if v_count <> cardinality(p_meeting_ids) then
        raise exception 'One or more meetings are not owned by this user'
            using errcode = '42501';
    end if;

    insert into public.meeting_assistant_jobs (
        owner_id, meeting_ids, question, requested_model
    ) values (
        p_owner_id, p_meeting_ids, btrim(p_question), nullif(btrim(p_requested_model), '')
    )
    returning * into v_job;
    return next v_job;
end;
$$;

create or replace function public.claim_meeting_assistant_job(
    p_worker_id text,
    p_lease_seconds integer default 300
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_worker_id is null or char_length(p_worker_id) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 30 and 3600 then
        raise exception 'Invalid assistant worker lease';
    end if;

    update public.meeting_assistant_jobs
       set status = 'failed', error_code = 'WORKER_LEASE_EXHAUSTED',
           completed_at = now(), updated_at = now(), locked_by = null, locked_until = null
     where status = 'processing' and locked_until < now()
       and attempt_count >= max_attempts;

    return query
    with candidate as (
        select id from public.meeting_assistant_jobs
         where attempt_count < max_attempts
           and ((status = 'queued' and available_at <= now())
             or (status = 'processing' and locked_until < now()))
         order by available_at, created_at
         for update skip locked limit 1
    )
    update public.meeting_assistant_jobs job
       set status = 'processing', attempt_count = job.attempt_count + 1,
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
      from candidate where job.id = candidate.id
    returning job.*;
end;
$$;

create or replace function public.renew_meeting_assistant_job_lease(
    p_job_id uuid, p_worker_id text, p_lease_seconds integer default 300
)
returns setof public.meeting_assistant_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_assistant_jobs
       set locked_until = now() + make_interval(secs => p_lease_seconds), updated_at = now()
     where id = p_job_id and status = 'processing' and locked_by = p_worker_id
       and locked_until > now()
    returning *;
$$;

create or replace function public.complete_meeting_assistant_job(
    p_job_id uuid, p_worker_id text, p_result jsonb
)
returns setof public.meeting_assistant_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_assistant_jobs
       set status = 'succeeded', result = p_result, error_code = null,
           completed_at = now(), updated_at = now(), locked_by = null, locked_until = null
     where id = p_job_id and status = 'processing' and locked_by = p_worker_id
       and locked_until > now()
    returning *;
$$;

create or replace function public.fail_meeting_assistant_job(
    p_job_id uuid, p_worker_id text, p_error_code text,
    p_retryable boolean default true, p_retry_delay_seconds integer default 30
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    update public.meeting_assistant_jobs
       set status = case when p_retryable and attempt_count < max_attempts then 'queued' else 'failed' end,
           error_code = left(coalesce(p_error_code, 'MEETING_ASSISTANT_FAILED'), 100),
           available_at = case when p_retryable and attempt_count < max_attempts
               then now() + make_interval(secs => greatest(0, least(p_retry_delay_seconds, 3600)))
               else available_at end,
           completed_at = case when p_retryable and attempt_count < max_attempts then null else now() end,
           updated_at = now(), locked_by = null, locked_until = null
     where id = p_job_id and status = 'processing' and locked_by = p_worker_id
       and locked_until > now();
    if not found then return; end if;
    return query select * from public.meeting_assistant_jobs where id = p_job_id;
end;
$$;

revoke all on function public.enqueue_meeting_assistant_job(uuid, uuid[], text, text)
    from public, anon, authenticated;
revoke all on function public.claim_meeting_assistant_job(text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_meeting_assistant_job_lease(uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.complete_meeting_assistant_job(uuid, text, jsonb)
    from public, anon, authenticated;
revoke all on function public.fail_meeting_assistant_job(uuid, text, text, boolean, integer)
    from public, anon, authenticated;

grant execute on function public.enqueue_meeting_assistant_job(uuid, uuid[], text, text) to service_role;
grant execute on function public.claim_meeting_assistant_job(text, integer) to service_role;
grant execute on function public.renew_meeting_assistant_job_lease(uuid, text, integer) to service_role;
grant execute on function public.complete_meeting_assistant_job(uuid, text, jsonb) to service_role;
grant execute on function public.fail_meeting_assistant_job(uuid, text, text, boolean, integer) to service_role;


-- Keep queued/derived assistant material from outliving its source meetings.
create or replace function public.delete_assistant_jobs_for_meeting()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    delete from public.meeting_assistant_jobs
     where owner_id = old.owner_id
       and old.id = any(meeting_ids);
    return old;
end;
$$;

drop trigger if exists meetings_delete_assistant_jobs on public.meetings;
create trigger meetings_delete_assistant_jobs
before delete on public.meetings
for each row execute function public.delete_assistant_jobs_for_meeting();
