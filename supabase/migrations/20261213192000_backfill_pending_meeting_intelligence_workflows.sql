-- Ensure pre-existing queued/processing notes jobs enter the API-owned workflow.
insert into public.meeting_intelligence_workflows (notes_job_id, owner_id, meeting_id)
select job.id, job.owner_id, job.meeting_id
  from public.meeting_notes_jobs as job
 where job.status in ('queued', 'processing')
on conflict (notes_job_id) do nothing;

notify pgrst, 'reload schema';
