-- Close the race where the Local Agent completes an inference job before the API
-- commits the workflow's waiting_inference checkpoint. The inference-terminal
-- trigger cannot see a workflow row that has not linked the inference job yet.
create or replace function public.resume_meeting_intelligence_after_checkpoint()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if new.status = 'waiting_inference'
       and new.current_inference_job_id is not null
       and (
           old.status is distinct from new.status
           or old.current_inference_job_id is distinct from new.current_inference_job_id
       )
       and exists (
           select 1
             from public.local_inference_jobs inference
            where inference.id = new.current_inference_job_id
              and inference.status in ('succeeded', 'failed', 'cancelled')
       ) then
        update public.meeting_intelligence_workflows
           set status = 'queued',
               available_at = now(),
               updated_at = now()
         where id = new.id
           and status = 'waiting_inference';
    end if;
    return new;
end;
$$;

revoke all on function public.resume_meeting_intelligence_after_checkpoint()
    from public, anon, authenticated;

drop trigger if exists workflow_checkpoint_resumes_terminal_inference
    on public.meeting_intelligence_workflows;
create trigger workflow_checkpoint_resumes_terminal_inference
after insert or update of status, current_inference_job_id
on public.meeting_intelligence_workflows
for each row
execute function public.resume_meeting_intelligence_after_checkpoint();
