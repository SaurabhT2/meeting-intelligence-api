-- API-owned semantic indexing lifecycle. Reuses meeting_assistant_jobs and local_inference_jobs.
create or replace function public.claim_meeting_assistant_index_job()
returns setof public.meeting_assistant_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    with candidate as (
        select id from public.meeting_assistant_jobs
         where operation = 'index' and (status = 'queued' or (status = 'processing' and updated_at < now() - interval '10 minutes'))
         order by created_at asc
         for update skip locked
         limit 1
    )
    update public.meeting_assistant_jobs job
       set status = 'processing', updated_at = now(), error_code = null
      from candidate
     where job.id = candidate.id
    returning job.*;
$$;

create or replace function public.checkpoint_meeting_assistant_index_inference(
    p_job_id uuid, p_owner_id uuid, p_inference_job_id uuid, p_workflow_state jsonb
)
returns setof public.meeting_assistant_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_assistant_jobs job
       set status = 'waiting_inference',
           result = jsonb_build_object(
             'local_inference_job_id', p_inference_job_id,
             'workflow_state', p_workflow_state
           ),
           updated_at = now(), error_code = null
     where job.id = p_job_id and job.owner_id = p_owner_id
       and job.operation = 'index' and job.status = 'processing'
       and exists (
         select 1 from public.local_inference_jobs inference
          where inference.id = p_inference_job_id
            and inference.provider = 'ollama'
            and inference.operation = 'embeddings'
       )
    returning job.*;
$$;

create or replace function public.resume_meeting_assistant_index_job(
    p_job_id uuid, p_owner_id uuid, p_inference_job_id uuid, p_workflow_state jsonb
)
returns setof public.meeting_assistant_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_assistant_jobs job
       set status = 'queued', result = p_workflow_state,
           updated_at = now(), error_code = null
     where job.id = p_job_id and job.owner_id = p_owner_id
       and job.operation = 'index' and job.status = 'waiting_inference'
       and job.result->>'local_inference_job_id' = p_inference_job_id::text
       and exists (
         select 1 from public.local_inference_jobs inference
          where inference.id = p_inference_job_id and inference.status = 'succeeded'
       )
    returning job.*;
$$;

create or replace function public.complete_meeting_assistant_index_job(
    p_job_id uuid, p_owner_id uuid, p_result jsonb
)
returns setof public.meeting_assistant_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_assistant_jobs job
       set status = 'succeeded', result = p_result, completed_at = now(),
           updated_at = now(), error_code = null
     where job.id = p_job_id and job.owner_id = p_owner_id
       and job.operation = 'index' and job.status = 'processing'
    returning job.*;
$$;

revoke all on function public.claim_meeting_assistant_index_job() from public, anon, authenticated;
revoke all on function public.checkpoint_meeting_assistant_index_inference(uuid, uuid, uuid, jsonb) from public, anon, authenticated;
revoke all on function public.resume_meeting_assistant_index_job(uuid, uuid, uuid, jsonb) from public, anon, authenticated;
revoke all on function public.complete_meeting_assistant_index_job(uuid, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.claim_meeting_assistant_index_job() to service_role;
grant execute on function public.checkpoint_meeting_assistant_index_inference(uuid, uuid, uuid, jsonb) to service_role;
grant execute on function public.resume_meeting_assistant_index_job(uuid, uuid, uuid, jsonb) to service_role;
grant execute on function public.complete_meeting_assistant_index_job(uuid, uuid, jsonb) to service_role;

create or replace function public.fail_meeting_assistant_index_job_from_inference(
    p_job_id uuid, p_owner_id uuid, p_inference_job_id uuid, p_error_code text
)
returns setof public.meeting_assistant_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    update public.meeting_assistant_jobs job
       set status = 'failed',
           error_code = left(coalesce(p_error_code, 'LOCAL_EMBEDDING_FAILED'), 100),
           completed_at = now(), updated_at = now()
     where job.id = p_job_id and job.owner_id = p_owner_id
       and job.operation = 'index' and job.status = 'waiting_inference'
       and job.result->>'local_inference_job_id' = p_inference_job_id::text
       and exists (
         select 1 from public.local_inference_jobs inference
          where inference.id = p_inference_job_id
            and inference.status in ('failed', 'cancelled', 'succeeded')
       )
    returning job.*;
$$;

revoke all on function public.fail_meeting_assistant_index_job_from_inference(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.fail_meeting_assistant_index_job_from_inference(uuid, uuid, uuid, text)
    to service_role;
