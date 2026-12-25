-- P2-31: bind the local inference queue to its data owner.
-- Workflow-linked legacy jobs are backfilled. Completed jobs that cannot be
-- attributed to an owner have their prompt/result payloads scrubbed before
-- owner_id is mandatory for payload-bearing jobs; scrubbed legacy metadata may remain unowned.

alter table public.local_inference_jobs
    add column if not exists owner_id uuid references auth.users(id) on delete cascade,
    add column if not exists payload_deleted_at timestamptz;

update public.local_inference_jobs job
   set owner_id = workflow.owner_id
  from public.meeting_intelligence_workflows workflow
 where job.idempotency_key ~* '^[0-9a-f-]{36}:'
   and substring(job.idempotency_key from 1 for 36) = workflow.id::text
   and job.owner_id is null;

do $$
begin
    if exists (select 1 from public.local_inference_jobs where owner_id is null and status in ('queued', 'processing')) then
        raise exception 'Cannot apply owner scoping while an unowned inference job is active';
    end if;
end;
$$;

-- 48 completed legacy queue rows in the live project had no surviving workflow
-- reference. Remove their prompt/result content while preserving operational metadata.
update public.local_inference_jobs
   set request = '{}'::jsonb,
       result = null,
       payload_deleted_at = now(),
       error_code = coalesce(error_code, 'LEGACY_UNOWNED_PAYLOAD_SCRUBBED'),
       updated_at = now()
 where owner_id is null;

alter table public.local_inference_jobs
    add constraint local_inference_jobs_owner_or_scrubbed_check
    check (
        owner_id is not null
        or (
            payload_deleted_at is not null
            and request = '{}'::jsonb
            and result is null
        )
    );
create index if not exists local_inference_jobs_owner_created_idx
    on public.local_inference_jobs (owner_id, created_at desc);

create index if not exists local_inference_jobs_payload_expiry_idx
    on public.local_inference_jobs (id, owner_id, created_at)
    where payload_deleted_at is null;

-- Replace the capability-aware enqueue RPC with a single owner-required signature.
drop function if exists public.enqueue_local_inference_job(text, text, jsonb, text, integer);
drop function if exists public.enqueue_local_inference_job(
    text, text, jsonb, text, integer, jsonb, integer
);

create or replace function public.enqueue_local_inference_job(
    p_provider text,
    p_operation text,
    p_request jsonb,
    p_idempotency_key text,
    p_owner_id uuid,
    p_max_attempts integer default 3,
    p_required_capabilities jsonb default '{}'::jsonb,
    p_priority integer default 100
)
returns setof public.local_inference_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_provider <> 'ollama'
       or p_operation not in ('chat_completions', 'embeddings')
       or p_request is null
       or jsonb_typeof(p_request) <> 'object'
       or nullif(trim(p_idempotency_key), '') is null
       or p_owner_id is null
       or p_max_attempts not between 1 and 10
       or p_required_capabilities is null
       or jsonb_typeof(p_required_capabilities) <> 'object'
       or p_priority not between 0 and 1000 then
        raise exception 'Invalid local inference request';
    end if;

    return query
    insert into public.local_inference_jobs (
        owner_id,
        provider,
        operation,
        request,
        idempotency_key,
        max_attempts,
        required_capabilities,
        priority
    )
    values (
        p_owner_id,
        p_provider,
        p_operation,
        p_request,
        p_idempotency_key,
        p_max_attempts,
        p_required_capabilities,
        p_priority
    )
    on conflict (idempotency_key)
    do update set idempotency_key = excluded.idempotency_key
    returning *;
end;
$$;

revoke all on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer
) from public, anon, authenticated;
grant execute on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer
) to service_role;
