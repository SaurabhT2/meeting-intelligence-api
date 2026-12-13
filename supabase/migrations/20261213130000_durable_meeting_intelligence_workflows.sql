-- Durable API-owned state for meeting-intelligence orchestration.
-- The Local Agent executes inference jobs only; it never claims these workflow rows.
create table if not exists public.meeting_intelligence_workflows (
    id uuid primary key default gen_random_uuid(),
    notes_job_id uuid not null unique references public.meeting_notes_jobs(id) on delete cascade,
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    status text not null default 'queued'
        check (status in ('queued', 'processing', 'waiting_inference', 'succeeded', 'failed', 'cancelled')),
    stage text not null default 'load_source',
    state jsonb not null default '{}'::jsonb check (jsonb_typeof(state) = 'object'),
    current_inference_job_id uuid references public.local_inference_jobs(id) on delete set null,
    locked_by text,
    locked_until timestamptz,
    attempt_count integer not null default 0 check (attempt_count >= 0),
    max_attempts integer not null default 5 check (max_attempts between 1 and 10),
    available_at timestamptz not null default now(),
    error_code text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    completed_at timestamptz,
    constraint meeting_intelligence_workflows_meeting_owner_fkey
        foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);

create index if not exists meeting_intelligence_workflows_ready_idx
    on public.meeting_intelligence_workflows (available_at, created_at)
    where status = 'queued';
create index if not exists meeting_intelligence_workflows_lease_idx
    on public.meeting_intelligence_workflows (locked_until)
    where status = 'processing';
create index if not exists meeting_intelligence_workflows_inference_idx
    on public.meeting_intelligence_workflows (current_inference_job_id)
    where status = 'waiting_inference';

alter table public.meeting_intelligence_workflows enable row level security;
revoke all privileges on public.meeting_intelligence_workflows from public, anon, authenticated;
grant select, insert, update, delete on public.meeting_intelligence_workflows to service_role;

create or replace function public.enqueue_meeting_intelligence_workflow(p_notes_job_id uuid)
returns setof public.meeting_intelligence_workflows
language plpgsql security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_notes public.meeting_notes_jobs%rowtype;
    v_workflow public.meeting_intelligence_workflows%rowtype;
begin
    select * into v_notes from public.meeting_notes_jobs where id = p_notes_job_id;
    if not found then raise exception 'Meeting-notes job not found'; end if;

    insert into public.meeting_intelligence_workflows(notes_job_id, owner_id, meeting_id)
    values (v_notes.id, v_notes.owner_id, v_notes.meeting_id)
    on conflict (notes_job_id) do update
       set notes_job_id = excluded.notes_job_id
    returning * into v_workflow;
    return next v_workflow;
end;
$$;

create or replace function public.claim_meeting_intelligence_workflow(
    p_worker_id text, p_lease_seconds integer default 120
)
returns setof public.meeting_intelligence_workflows
language plpgsql security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_worker_id is null or char_length(p_worker_id) not between 1 and 128
       or p_lease_seconds not between 30 and 900 then
        raise exception 'Invalid meeting-intelligence workflow lease';
    end if;

    update public.meeting_intelligence_workflows
       set status = 'failed', error_code = 'WORKFLOW_LEASE_EXHAUSTED',
           completed_at = now(), updated_at = now(), locked_by = null, locked_until = null
     where status = 'processing' and locked_until < now()
       and attempt_count >= max_attempts;

    return query
    with candidate as (
        select id from public.meeting_intelligence_workflows
         where attempt_count < max_attempts
           and available_at <= now()
           and (status = 'queued' or (status = 'processing' and locked_until < now()))
         order by available_at, created_at
         for update skip locked limit 1
    )
    update public.meeting_intelligence_workflows w
       set status = 'processing', attempt_count = w.attempt_count + 1,
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
      from candidate where w.id = candidate.id
    returning w.*;
end;
$$;

create or replace function public.renew_meeting_intelligence_workflow_lease(
    p_workflow_id uuid, p_worker_id text, p_lease_seconds integer default 120
)
returns setof public.meeting_intelligence_workflows
language sql security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_intelligence_workflows
       set locked_until = now() + make_interval(secs => p_lease_seconds), updated_at = now()
     where id = p_workflow_id and status = 'processing'
       and locked_by = p_worker_id and locked_until > now()
    returning *;
$$;

create or replace function public.wait_meeting_intelligence_for_inference(
    p_workflow_id uuid, p_worker_id text, p_inference_job_id uuid, p_stage text, p_state jsonb
)
returns setof public.meeting_intelligence_workflows
language sql security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_intelligence_workflows
       set status = 'waiting_inference', stage = p_stage, state = coalesce(p_state, '{}'::jsonb),
           current_inference_job_id = p_inference_job_id,
           locked_by = null, locked_until = null, error_code = null, updated_at = now()
     where id = p_workflow_id and status = 'processing'
       and locked_by = p_worker_id and locked_until > now()
    returning *;
$$;

create or replace function public.resume_meeting_intelligence_after_inference(p_inference_job_id uuid)
returns setof public.meeting_intelligence_workflows
language plpgsql security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if not exists (
        select 1 from public.local_inference_jobs
         where id = p_inference_job_id and status in ('succeeded', 'failed', 'cancelled')
    ) then
        raise exception 'Inference job is not in a terminal state';
    end if;
    return query
    update public.meeting_intelligence_workflows
       set status = 'queued', current_inference_job_id = null,
           available_at = now(), updated_at = now()
     where current_inference_job_id = p_inference_job_id
       and status = 'waiting_inference'
    returning *;
end;
$$;

create or replace function public.complete_meeting_intelligence_workflow(
    p_workflow_id uuid, p_worker_id text, p_state jsonb
)
returns setof public.meeting_intelligence_workflows
language sql security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_intelligence_workflows
       set status = 'succeeded', stage = 'completed', state = coalesce(p_state, state),
           completed_at = now(), updated_at = now(), locked_by = null, locked_until = null,
           current_inference_job_id = null, error_code = null
     where id = p_workflow_id and status = 'processing'
       and locked_by = p_worker_id and locked_until > now()
    returning *;
$$;

create or replace function public.fail_meeting_intelligence_workflow(
    p_workflow_id uuid, p_worker_id text, p_error_code text,
    p_retryable boolean default true, p_retry_delay_seconds integer default 30
)
returns setof public.meeting_intelligence_workflows
language plpgsql security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_intelligence_workflows
       set status = case when p_retryable and attempt_count < max_attempts then 'queued' else 'failed' end,
           error_code = left(coalesce(p_error_code, 'MEETING_INTELLIGENCE_FAILED'), 100),
           available_at = case when p_retryable and attempt_count < max_attempts
               then now() + make_interval(secs => greatest(0, least(p_retry_delay_seconds, 3600)))
               else available_at end,
           completed_at = case when p_retryable and attempt_count < max_attempts then null else now() end,
           updated_at = now(), locked_by = null, locked_until = null,
           current_inference_job_id = null
     where id = p_workflow_id and status = 'processing'
       and locked_by = p_worker_id and locked_until > now()
    returning *;
$$;

revoke all on function public.enqueue_meeting_intelligence_workflow(uuid) from public, anon, authenticated;
revoke all on function public.claim_meeting_intelligence_workflow(text, integer) from public, anon, authenticated;
revoke all on function public.renew_meeting_intelligence_workflow_lease(uuid, text, integer) from public, anon, authenticated;
revoke all on function public.wait_meeting_intelligence_for_inference(uuid, text, uuid, text, jsonb) from public, anon, authenticated;
revoke all on function public.resume_meeting_intelligence_after_inference(uuid) from public, anon, authenticated;
revoke all on function public.complete_meeting_intelligence_workflow(uuid, text, jsonb) from public, anon, authenticated;
revoke all on function public.fail_meeting_intelligence_workflow(uuid, text, text, boolean, integer) from public, anon, authenticated;
grant execute on function public.enqueue_meeting_intelligence_workflow(uuid) to service_role;
grant execute on function public.claim_meeting_intelligence_workflow(text, integer) to service_role;
grant execute on function public.renew_meeting_intelligence_workflow_lease(uuid, text, integer) to service_role;
grant execute on function public.wait_meeting_intelligence_for_inference(uuid, text, uuid, text, jsonb) to service_role;
grant execute on function public.resume_meeting_intelligence_after_inference(uuid) to service_role;
grant execute on function public.complete_meeting_intelligence_workflow(uuid, text, jsonb) to service_role;
grant execute on function public.fail_meeting_intelligence_workflow(uuid, text, text, boolean, integer) to service_role;
