-- Workflow claim count tracks crash recovery, not normal one-step state-machine progress.
create or replace function public.claim_meeting_intelligence_workflow(
    p_worker_id text, p_lease_seconds integer default 120
)
returns setof public.meeting_intelligence_workflows
language plpgsql
security invoker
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
        select id, status as previous_status
          from public.meeting_intelligence_workflows
         where attempt_count < max_attempts
           and available_at <= now()
           and (status = 'queued' or (status = 'processing' and locked_until < now()))
         order by available_at, created_at
         for update skip locked limit 1
    )
    update public.meeting_intelligence_workflows w
       set status = 'processing',
           attempt_count = w.attempt_count + case when candidate.previous_status = 'processing' then 1 else 0 end,
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
      from candidate where w.id = candidate.id
    returning w.*;
end;
$$;

create or replace function public.fail_meeting_intelligence_workflow(
    p_workflow_id uuid, p_worker_id text, p_error_code text,
    p_retryable boolean default true, p_retry_delay_seconds integer default 30
)
returns setof public.meeting_intelligence_workflows
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_intelligence_workflows
       set attempt_count = attempt_count + case when p_retryable then 1 else 0 end,
           status = case
               when p_retryable and attempt_count + 1 < max_attempts then 'queued'
               else 'failed'
           end,
           error_code = left(coalesce(p_error_code, 'MEETING_INTELLIGENCE_FAILED'), 100),
           available_at = case
               when p_retryable and attempt_count + 1 < max_attempts
                   then now() + make_interval(secs => greatest(0, least(p_retry_delay_seconds, 3600)))
               else available_at end,
           completed_at = case
               when p_retryable and attempt_count + 1 < max_attempts then null else now() end,
           updated_at = now(), locked_by = null, locked_until = null,
           current_inference_job_id = null
     where id = p_workflow_id and status = 'processing'
       and locked_by = p_worker_id and locked_until > now()
    returning *;
$$;

notify pgrst, 'reload schema';
