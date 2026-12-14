-- Route Meeting Assistant Q&A through the API-owned Ollama inference queue.
-- The Local Agent only receives model requests; retrieval, prompt construction,
-- citation validation and job persistence remain in the API.

alter table public.meeting_assistant_jobs
    drop constraint if exists meeting_assistant_jobs_status_check;

alter table public.meeting_assistant_jobs
    add constraint meeting_assistant_jobs_status_check
    check (status in ('queued', 'processing', 'waiting_inference', 'succeeded', 'failed', 'cancelled'));

create or replace function public.start_meeting_assistant_inference(
    p_job_id uuid,
    p_owner_id uuid,
    p_inference_job_id uuid,
    p_workflow_state jsonb
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_job_id is null or p_owner_id is null or p_inference_job_id is null
       or p_workflow_state is null or jsonb_typeof(p_workflow_state) <> 'object' then
        raise exception 'Invalid assistant inference checkpoint';
    end if;

    return query
    update public.meeting_assistant_jobs
       set status = 'waiting_inference',
           result = jsonb_build_object(
               'local_inference_job_id', p_inference_job_id,
               'workflow_state', p_workflow_state
           ),
           error_code = null,
           locked_by = null,
           locked_until = null,
           updated_at = now()
     where id = p_job_id
       and owner_id = p_owner_id
       and status = 'queued'
       and exists (
           select 1 from public.local_inference_jobs inference
            where inference.id = p_inference_job_id
              and inference.provider = 'ollama'
              and inference.operation = 'chat_completions'
       )
    returning *;
end;
$$;

create or replace function public.complete_meeting_assistant_job_from_inference(
    p_job_id uuid,
    p_owner_id uuid,
    p_inference_job_id uuid,
    p_result jsonb
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_result is null or jsonb_typeof(p_result) <> 'object' then
        raise exception 'Invalid assistant inference result';
    end if;

    return query
    update public.meeting_assistant_jobs job
       set status = 'succeeded',
           result = p_result,
           error_code = null,
           completed_at = now(),
           updated_at = now(),
           locked_by = null,
           locked_until = null
     where job.id = p_job_id
       and job.owner_id = p_owner_id
       and job.status = 'waiting_inference'
       and job.result->>'local_inference_job_id' = p_inference_job_id::text
       and exists (
           select 1 from public.local_inference_jobs inference
            where inference.id = p_inference_job_id
              and inference.status = 'succeeded'
       )
    returning job.*;
end;
$$;

create or replace function public.fail_meeting_assistant_job_from_inference(
    p_job_id uuid,
    p_owner_id uuid,
    p_inference_job_id uuid,
    p_error_code text
)
returns setof public.meeting_assistant_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_assistant_jobs job
       set status = 'failed',
           error_code = left(coalesce(p_error_code, 'LOCAL_INFERENCE_FAILED'), 100),
           completed_at = now(),
           updated_at = now(),
           locked_by = null,
           locked_until = null
     where job.id = p_job_id
       and job.owner_id = p_owner_id
       and job.status = 'waiting_inference'
       and job.result->>'local_inference_job_id' = p_inference_job_id::text
       and exists (
           select 1 from public.local_inference_jobs inference
            where inference.id = p_inference_job_id
              and inference.status in ('failed', 'cancelled', 'succeeded')
       )
    returning job.*;
$$;

revoke all on function public.start_meeting_assistant_inference(uuid, uuid, uuid, jsonb)
    from public, anon, authenticated;
revoke all on function public.complete_meeting_assistant_job_from_inference(uuid, uuid, uuid, jsonb)
    from public, anon, authenticated;
revoke all on function public.fail_meeting_assistant_job_from_inference(uuid, uuid, uuid, text)
    from public, anon, authenticated;

grant execute on function public.start_meeting_assistant_inference(uuid, uuid, uuid, jsonb)
    to service_role;
grant execute on function public.complete_meeting_assistant_job_from_inference(uuid, uuid, uuid, jsonb)
    to service_role;
grant execute on function public.fail_meeting_assistant_job_from_inference(uuid, uuid, uuid, text)
    to service_role;
