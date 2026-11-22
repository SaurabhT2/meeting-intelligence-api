-- M2.0: durable asynchronous meeting-notes queue for the shared local inference agent.
create table if not exists public.meeting_notes_jobs (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    requested_model text,
    status text not null default 'queued'
        check (status in ('queued', 'processing', 'succeeded', 'failed', 'cancelled')),
    artifact_id uuid references public.meeting_artifacts(id) on delete set null,
    generated_by text,
    error_code text,
    attempt_count integer not null default 0 check (attempt_count >= 0),
    max_attempts integer not null default 3 check (max_attempts between 1 and 10),
    available_at timestamptz not null default now(),
    locked_by text,
    locked_until timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    completed_at timestamptz,
    constraint meeting_notes_jobs_meeting_owner_fkey
        foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);

alter table public.meeting_notes_jobs enable row level security;
revoke all privileges on public.meeting_notes_jobs from public, anon, authenticated;
grant select, insert, update, delete on public.meeting_notes_jobs to service_role;

create index if not exists meeting_notes_jobs_ready_idx
    on public.meeting_notes_jobs (available_at, created_at)
    where status = 'queued';
create index if not exists meeting_notes_jobs_expired_lease_idx
    on public.meeting_notes_jobs (locked_until)
    where status = 'processing';
create index if not exists meeting_notes_jobs_owner_meeting_idx
    on public.meeting_notes_jobs (owner_id, meeting_id, created_at desc);
create unique index if not exists meeting_notes_jobs_one_active_per_meeting
    on public.meeting_notes_jobs (owner_id, meeting_id)
    where status in ('queued', 'processing');

create or replace function public.enqueue_meeting_notes_job(
    p_owner_id uuid,
    p_meeting_id uuid,
    p_requested_model text default null
)
returns setof public.meeting_notes_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_job public.meeting_notes_jobs%rowtype;
begin
    if p_owner_id is null or p_meeting_id is null then
        raise exception 'Owner and meeting identifiers are required';
    end if;

    select * into v_job
      from public.meeting_notes_jobs
     where owner_id = p_owner_id
       and meeting_id = p_meeting_id
       and status in ('queued', 'processing')
     order by created_at desc
     limit 1;
    if found then
        return next v_job;
        return;
    end if;

    insert into public.meeting_notes_jobs (owner_id, meeting_id, requested_model)
    values (p_owner_id, p_meeting_id, nullif(p_requested_model, ''))
    returning * into v_job;

    return next v_job;
exception when unique_violation then
    select * into v_job
      from public.meeting_notes_jobs
     where owner_id = p_owner_id
       and meeting_id = p_meeting_id
       and status in ('queued', 'processing')
     order by created_at desc
     limit 1;
    if found then
        return next v_job;
        return;
    end if;
    raise;
end;
$$;

create or replace function public.claim_meeting_notes_job(
    p_worker_id text,
    p_lease_seconds integer default 300
)
returns setof public.meeting_notes_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_worker_id is null or char_length(p_worker_id) not between 1 and 128 then
        raise exception 'Invalid worker id';
    end if;
    if p_lease_seconds is null or p_lease_seconds not between 30 and 3600 then
        raise exception 'Lease duration must be between 30 and 3600 seconds';
    end if;

    update public.meeting_notes_jobs
       set status = 'failed',
           error_code = 'WORKER_LEASE_EXHAUSTED',
           completed_at = now(),
           updated_at = now(),
           locked_by = null,
           locked_until = null
     where status = 'processing'
       and locked_until < now()
       and attempt_count >= max_attempts;

    return query
    with candidate as (
        select id
          from public.meeting_notes_jobs
         where attempt_count < max_attempts
           and (
               (status = 'queued' and available_at <= now())
               or (status = 'processing' and locked_until < now())
           )
         order by available_at, created_at
         for update skip locked
         limit 1
    )
    update public.meeting_notes_jobs as job
       set status = 'processing',
           attempt_count = job.attempt_count + 1,
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
      from candidate
     where job.id = candidate.id
    returning job.*;
end;
$$;

create or replace function public.renew_meeting_notes_job_lease(
    p_job_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 300
)
returns setof public.meeting_notes_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_notes_jobs
       set locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
     where id = p_job_id
       and status = 'processing'
       and locked_by = p_worker_id
       and locked_until > now()
    returning *;
$$;

create or replace function public.complete_meeting_notes_job(
    p_job_id uuid,
    p_worker_id text,
    p_notes jsonb,
    p_generated_by text
)
returns setof public.meeting_notes_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_job public.meeting_notes_jobs%rowtype;
    v_artifact_id uuid;
begin
    select * into v_job
      from public.meeting_notes_jobs
     where id = p_job_id
       and status = 'processing'
       and locked_by = p_worker_id
       and locked_until > now()
     for update;
    if not found then
        return;
    end if;

    insert into public.meeting_artifacts (
        owner_id, meeting_id, artifact_type, content, generated_by
    ) values (
        v_job.owner_id,
        v_job.meeting_id,
        'custom',
        jsonb_build_object(
            'kind', 'meeting_notes',
            'schema_version', '1.0',
            'notes', p_notes
        ),
        p_generated_by
    )
    returning id into v_artifact_id;

    return query
    update public.meeting_notes_jobs
       set status = 'succeeded',
           artifact_id = v_artifact_id,
           generated_by = p_generated_by,
           error_code = null,
           completed_at = now(),
           updated_at = now(),
           locked_by = null,
           locked_until = null
     where id = p_job_id
    returning *;
end;
$$;

create or replace function public.fail_meeting_notes_job(
    p_job_id uuid,
    p_worker_id text,
    p_error_code text,
    p_retryable boolean default true,
    p_retry_delay_seconds integer default 30
)
returns setof public.meeting_notes_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_retry boolean;
begin
    update public.meeting_notes_jobs
       set status = case
               when p_retryable and attempt_count < max_attempts then 'queued'
               else 'failed'
           end,
           error_code = left(coalesce(p_error_code, 'MEETING_NOTES_GENERATION_FAILED'), 100),
           available_at = case
               when p_retryable and attempt_count < max_attempts
                   then now() + make_interval(secs => greatest(0, least(p_retry_delay_seconds, 3600)))
               else available_at
           end,
           completed_at = case
               when p_retryable and attempt_count < max_attempts then null
               else now()
           end,
           updated_at = now(),
           locked_by = null,
           locked_until = null
     where id = p_job_id
       and status = 'processing'
       and locked_by = p_worker_id
       and locked_until > now()
    returning (status = 'queued') into v_retry;

    if not found then
        return;
    end if;

    return query select * from public.meeting_notes_jobs where id = p_job_id;
end;
$$;

revoke all on function public.enqueue_meeting_notes_job(uuid, uuid, text)
    from public, anon, authenticated;
revoke all on function public.claim_meeting_notes_job(text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_meeting_notes_job_lease(uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.complete_meeting_notes_job(uuid, text, jsonb, text)
    from public, anon, authenticated;
revoke all on function public.fail_meeting_notes_job(uuid, text, text, boolean, integer)
    from public, anon, authenticated;

grant execute on function public.enqueue_meeting_notes_job(uuid, uuid, text) to service_role;
grant execute on function public.claim_meeting_notes_job(text, integer) to service_role;
grant execute on function public.renew_meeting_notes_job_lease(uuid, text, integer) to service_role;
grant execute on function public.complete_meeting_notes_job(uuid, text, jsonb, text) to service_role;
grant execute on function public.fail_meeting_notes_job(uuid, text, text, boolean, integer) to service_role;
