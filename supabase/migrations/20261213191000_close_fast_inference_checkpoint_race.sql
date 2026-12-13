-- Close the race where an inference job can finish before the workflow writes
-- its waiting_inference checkpoint. Either this function observes the terminal
-- result, or the inference completion trigger observes the waiting workflow.
create or replace function public.wait_meeting_intelligence_for_inference(
    p_workflow_id uuid,
    p_worker_id text,
    p_inference_job_id uuid,
    p_stage text,
    p_state jsonb
)
returns setof public.meeting_intelligence_workflows
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_workflow public.meeting_intelligence_workflows%rowtype;
begin
    update public.meeting_intelligence_workflows
       set status = 'waiting_inference',
           stage = p_stage,
           state = coalesce(p_state, '{}'::jsonb),
           current_inference_job_id = p_inference_job_id,
           locked_by = null,
           locked_until = null,
           error_code = null,
           updated_at = now()
     where id = p_workflow_id
       and status = 'processing'
       and locked_by = p_worker_id
       and locked_until > now()
    returning * into v_workflow;

    if not found then
        return;
    end if;

    if not exists (
        select 1
          from public.local_inference_jobs
         where id = p_inference_job_id
           and status not in ('succeeded', 'failed', 'cancelled')
    ) then
        update public.meeting_intelligence_workflows
           set status = 'queued',
               available_at = now(),
               updated_at = now()
         where id = p_workflow_id
           and status = 'waiting_inference'
        returning * into v_workflow;
    end if;

    return next v_workflow;
end;
$$;

revoke all on function public.wait_meeting_intelligence_for_inference(uuid, text, uuid, text, jsonb)
    from public, anon, authenticated;
grant execute on function public.wait_meeting_intelligence_for_inference(uuid, text, uuid, text, jsonb)
    to service_role;

notify pgrst, 'reload schema';
