-- Generic inference queue: application workflows construct requests and consume results in the API.
-- The Local Agent only claims and executes the requested local model operation.
create table if not exists public.local_inference_jobs (
    id uuid primary key default gen_random_uuid(),
    provider text not null check (provider in ('ollama')),
    operation text not null check (operation in ('chat_completions', 'embeddings')),
    request jsonb not null,
    idempotency_key text not null unique,
    result jsonb,
    status text not null default 'queued'
      check (status in ('queued','processing','succeeded','failed','cancelled')),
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
alter table public.local_inference_jobs enable row level security;
revoke all privileges on public.local_inference_jobs from public, anon, authenticated;
grant select, insert, update on public.local_inference_jobs to service_role;
create index if not exists local_inference_jobs_ready_idx
  on public.local_inference_jobs(available_at,created_at) where status='queued';
create index if not exists local_inference_jobs_lease_idx
  on public.local_inference_jobs(locked_until) where status='processing';

create or replace function public.enqueue_local_inference_job(
  p_provider text, p_operation text, p_request jsonb, p_idempotency_key text, p_max_attempts integer default 3
) returns setof public.local_inference_jobs
language plpgsql security invoker set search_path=pg_catalog,public,pg_temp as $$
begin
  if p_provider <> 'ollama' or p_operation not in ('chat_completions','embeddings')
     or p_request is null or jsonb_typeof(p_request) <> 'object'
     or nullif(trim(p_idempotency_key), '') is null
     or p_max_attempts not between 1 and 10 then
    raise exception 'Invalid local inference request';
  end if;
  return query insert into public.local_inference_jobs(provider,operation,request,idempotency_key,max_attempts)
    values(p_provider,p_operation,p_request,p_idempotency_key,p_max_attempts)
    on conflict (idempotency_key) do update set idempotency_key=excluded.idempotency_key returning *;
end; $$;

create or replace function public.claim_local_inference_job(
  p_worker_id text,p_lease_seconds integer default 300
) returns setof public.local_inference_jobs
language plpgsql security invoker set search_path=pg_catalog,public,pg_temp as $$
begin
  if p_worker_id is null or char_length(p_worker_id) not between 1 and 128
     or p_lease_seconds not between 30 and 3600 then
    raise exception 'Invalid local inference lease request';
  end if;
  update public.local_inference_jobs set status='failed',error_code='WORKER_LEASE_EXHAUSTED',
    completed_at=now(),updated_at=now(),locked_by=null,locked_until=null
    where status='processing' and locked_until<now() and attempt_count>=max_attempts;
  return query with candidate as (
    select id from public.local_inference_jobs where attempt_count<max_attempts
      and ((status='queued' and available_at<=now()) or (status='processing' and locked_until<now()))
    order by available_at,created_at for update skip locked limit 1
  ) update public.local_inference_jobs j set status='processing',
      attempt_count=j.attempt_count+1,locked_by=p_worker_id,
      locked_until=now()+make_interval(secs=>p_lease_seconds),updated_at=now()
    from candidate where j.id=candidate.id returning j.*;
end; $$;

create or replace function public.renew_local_inference_job_lease(
  p_job_id uuid,p_worker_id text,p_lease_seconds integer default 300
) returns setof public.local_inference_jobs
language sql security invoker set search_path=pg_catalog,public,pg_temp as $$
  update public.local_inference_jobs set locked_until=now()+make_interval(secs=>p_lease_seconds),
    updated_at=now() where id=p_job_id and status='processing' and locked_by=p_worker_id
    and locked_until>now() returning *;
$$;

create or replace function public.complete_local_inference_job(
  p_job_id uuid,p_worker_id text,p_result jsonb
) returns setof public.local_inference_jobs
language sql security invoker set search_path=pg_catalog,public,pg_temp as $$
  update public.local_inference_jobs set status='succeeded',result=p_result,error_code=null,
    completed_at=now(),updated_at=now(),locked_by=null,locked_until=null
    where id=p_job_id and status='processing' and locked_by=p_worker_id
      and locked_until>now() returning *;
$$;

create or replace function public.fail_local_inference_job(
  p_job_id uuid,p_worker_id text,p_error_code text,p_retryable boolean default true,
  p_retry_delay_seconds integer default 30
) returns setof public.local_inference_jobs
language plpgsql security invoker set search_path=pg_catalog,public,pg_temp as $$
declare current_job public.local_inference_jobs;
begin
  select * into current_job from public.local_inference_jobs
   where id=p_job_id and status='processing' and locked_by=p_worker_id and locked_until>now()
   for update;
  if not found then return; end if;
  update public.local_inference_jobs set
    status=case when p_retryable and attempt_count<max_attempts then 'queued' else 'failed' end,
    error_code=p_error_code,available_at=now()+make_interval(secs=>greatest(0,p_retry_delay_seconds)),
    completed_at=case when not p_retryable or attempt_count>=max_attempts then now() else null end,
    updated_at=now(),locked_by=null,locked_until=null
    where id=p_job_id returning * into current_job;
  return next current_job;
end; $$;

revoke all on function public.enqueue_local_inference_job(text,text,jsonb,text,integer) from public, anon, authenticated;
revoke all on function public.claim_local_inference_job(text,integer) from public, anon, authenticated;
revoke all on function public.renew_local_inference_job_lease(uuid,text,integer) from public, anon, authenticated;
revoke all on function public.complete_local_inference_job(uuid,text,jsonb) from public, anon, authenticated;
revoke all on function public.fail_local_inference_job(uuid,text,text,boolean,integer) from public, anon, authenticated;
grant execute on function public.enqueue_local_inference_job(text,text,jsonb,text,integer) to service_role;
grant execute on function public.claim_local_inference_job(text,integer) to service_role;
grant execute on function public.renew_local_inference_job_lease(uuid,text,integer) to service_role;
grant execute on function public.complete_local_inference_job(uuid,text,jsonb) to service_role;
grant execute on function public.fail_local_inference_job(uuid,text,text,boolean,integer) to service_role;
