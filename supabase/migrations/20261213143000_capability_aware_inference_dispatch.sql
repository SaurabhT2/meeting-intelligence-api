-- Capability-aware inference dispatch for interchangeable local or remote GPU workers.
-- A worker advertises what it can execute; the API only leases compatible jobs.
alter table public.local_inference_jobs
  add column if not exists required_capabilities jsonb not null default '{}'::jsonb,
  add column if not exists priority integer not null default 100;

alter table public.local_inference_jobs
  drop constraint if exists local_inference_jobs_required_capabilities_object;
alter table public.local_inference_jobs
  add constraint local_inference_jobs_required_capabilities_object
  check (jsonb_typeof(required_capabilities) = 'object');
alter table public.local_inference_jobs
  drop constraint if exists local_inference_jobs_priority_range;
alter table public.local_inference_jobs
  add constraint local_inference_jobs_priority_range
  check (priority between 0 and 1000);

create index if not exists local_inference_jobs_dispatch_idx
  on public.local_inference_jobs(priority, available_at, created_at)
  where status = 'queued';

-- Replace the old two-argument function so PostgREST has one unambiguous signature.
drop function if exists public.claim_local_inference_job(text, integer);
create or replace function public.claim_local_inference_job(
  p_worker_id text,
  p_lease_seconds integer default 300,
  p_capabilities jsonb default '{}'::jsonb
) returns setof public.local_inference_jobs
language plpgsql security invoker set search_path=pg_catalog,public,pg_temp as $$
begin
  if p_worker_id is null or char_length(p_worker_id) not between 1 and 128
     or p_lease_seconds not between 30 and 3600
     or p_capabilities is null or jsonb_typeof(p_capabilities) <> 'object' then
    raise exception 'Invalid local inference lease request';
  end if;

  update public.local_inference_jobs set status='failed',error_code='WORKER_LEASE_EXHAUSTED',
    completed_at=now(),updated_at=now(),locked_by=null,locked_until=null
    where status='processing' and locked_until<now() and attempt_count>=max_attempts;

  return query with candidate as (
    select id from public.local_inference_jobs
    where attempt_count < max_attempts
      -- Empty capabilities preserve compatibility with the current single-worker agent.
      -- New/multi-worker agents must advertise capabilities to receive filtered work.
      and (p_capabilities = '{}'::jsonb or required_capabilities <@ p_capabilities)
      and ((status='queued' and available_at<=now())
        or (status='processing' and locked_until<now()))
    order by priority asc, available_at asc, created_at asc
    for update skip locked limit 1
  )
  update public.local_inference_jobs j set status='processing',
      attempt_count=j.attempt_count+1,locked_by=p_worker_id,
      locked_until=now()+make_interval(secs=>p_lease_seconds),updated_at=now()
    from candidate where j.id=candidate.id returning j.*;
end;
$$;

revoke all on function public.claim_local_inference_job(text,integer,jsonb)
  from public, anon, authenticated;
grant execute on function public.claim_local_inference_job(text,integer,jsonb)
  to service_role;
