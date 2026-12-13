-- Resume API-owned meeting workflows atomically when their Local Agent inference finishes.
-- The trigger covers success, terminal failure, cancellation, and lease-exhaustion transitions.
create or replace function public.resume_meeting_intelligence_on_inference_terminal()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if new.status in ('succeeded', 'failed', 'cancelled')
       and old.status is distinct from new.status then
        update public.meeting_intelligence_workflows
           set status = 'queued',
               available_at = now(),
               updated_at = now()
         where current_inference_job_id = new.id
           and status = 'waiting_inference';
    end if;
    return new;
end;
$$;

revoke all on function public.resume_meeting_intelligence_on_inference_terminal()
    from public, anon, authenticated;

drop trigger if exists local_inference_terminal_resumes_workflow
    on public.local_inference_jobs;
create trigger local_inference_terminal_resumes_workflow
after update of status on public.local_inference_jobs
for each row
execute function public.resume_meeting_intelligence_on_inference_terminal();
