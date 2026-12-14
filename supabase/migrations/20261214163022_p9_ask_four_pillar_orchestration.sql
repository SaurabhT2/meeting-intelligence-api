-- P9: multi-stage, API-owned Ask orchestration.
-- Query embeddings and answer generation both run through the Local Agent queue.
-- Retrieval, entity expansion, evidence fusion and citation validation stay in the API.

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
       and operation = 'ask'
       and status = 'queued'
       and exists (
           select 1 from public.local_inference_jobs inference
            where inference.id = p_inference_job_id
              and inference.provider = 'ollama'
              and inference.operation in ('embeddings', 'chat_completions')
       )
    returning *;
end;
$$;

create or replace function public.advance_meeting_assistant_inference(
    p_job_id uuid,
    p_owner_id uuid,
    p_previous_inference_job_id uuid,
    p_next_inference_job_id uuid,
    p_workflow_state jsonb
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_job_id is null or p_owner_id is null
       or p_previous_inference_job_id is null or p_next_inference_job_id is null
       or p_workflow_state is null or jsonb_typeof(p_workflow_state) <> 'object' then
        raise exception 'Invalid assistant inference transition';
    end if;

    return query
    update public.meeting_assistant_jobs job
       set result = jsonb_build_object(
               'local_inference_job_id', p_next_inference_job_id,
               'workflow_state', p_workflow_state
           ),
           error_code = null,
           updated_at = now()
     where job.id = p_job_id
       and job.owner_id = p_owner_id
       and job.operation = 'ask'
       and job.status = 'waiting_inference'
       and job.result->>'local_inference_job_id' = p_previous_inference_job_id::text
       and exists (
           select 1 from public.local_inference_jobs previous
            where previous.id = p_previous_inference_job_id
              and previous.provider = 'ollama'
              and previous.status = 'succeeded'
       )
       and exists (
           select 1 from public.local_inference_jobs next_job
            where next_job.id = p_next_inference_job_id
              and next_job.provider = 'ollama'
              and next_job.operation = 'chat_completions'
       )
    returning job.*;
end;
$$;

revoke all on function public.start_meeting_assistant_inference(uuid, uuid, uuid, jsonb)
    from public, anon, authenticated;
revoke all on function public.advance_meeting_assistant_inference(uuid, uuid, uuid, uuid, jsonb)
    from public, anon, authenticated;

grant execute on function public.start_meeting_assistant_inference(uuid, uuid, uuid, jsonb)
    to service_role;
grant execute on function public.advance_meeting_assistant_inference(uuid, uuid, uuid, uuid, jsonb)
    to service_role;
