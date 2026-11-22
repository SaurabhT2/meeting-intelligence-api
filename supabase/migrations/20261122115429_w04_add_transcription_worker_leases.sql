-- W0.4: durable worker leases, retries, and result metadata.
-- This migration is committed for review only; it has not been applied to a Supabase project.

alter table public.transcription_jobs
    add column if not exists attempt_count integer not null default 0
        check (attempt_count >= 0),
    add column if not exists max_attempts integer not null default 3
        check (max_attempts between 1 and 10),
    add column if not exists available_at timestamptz not null default now(),
    add column if not exists locked_by text,
    add column if not exists locked_until timestamptz,
    add column if not exists audio_object_path text,
    add column if not exists result jsonb;

alter table public.transcription_jobs
    drop constraint if exists transcription_jobs_check;
alter table public.transcription_jobs
    add constraint transcription_jobs_completion_consistency_check
    check (completed_at is null or status = 'cancelled' or started_at is not null);

create index if not exists transcription_jobs_ready_idx
    on public.transcription_jobs (available_at, created_at)
    where status = 'queued';

create index if not exists transcription_jobs_expired_lease_idx
    on public.transcription_jobs (locked_until)
    where status = 'processing';

-- Atomic single-job claim. SKIP LOCKED prevents two workers claiming the same row.
-- The function is intentionally callable only by the server-side service_role.
create or replace function public.claim_transcription_job(
    p_worker_id text,
    p_lease_seconds integer default 300
)
returns setof public.transcription_jobs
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

    update public.transcription_jobs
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
          from public.transcription_jobs
         where attempt_count < max_attempts
           and (
               (status = 'queued' and available_at <= now())
               or (status = 'processing' and locked_until < now())
           )
         order by available_at, created_at
         for update skip locked
         limit 1
    )
    update public.transcription_jobs as job
       set status = 'processing',
           attempt_count = job.attempt_count + 1,
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(job.started_at, now()),
           updated_at = now()
      from candidate
     where job.id = candidate.id
    returning job.*;
end;
$$;

revoke all on function public.claim_transcription_job(text, integer)
    from public, anon, authenticated;
grant execute on function public.claim_transcription_job(text, integer)
    to service_role;

-- New public-schema objects are not automatically exposed by current Supabase
-- Data API defaults. Explicitly grant only the server role the table privileges
-- required by the API/worker; RLS remains enabled for user-scoped access paths.
grant select, insert, update, delete on public.transcription_jobs to service_role;
