-- Legacy notes jobs predate templates and have a null template_id. Map them to
-- the built-in General meeting template so the API and clients can retrieve them
-- through the current default-template contract.
update public.meeting_notes_jobs as legacy
   set status = 'cancelled',
       error_code = 'SUPERSEDED_BY_DEFAULT_TEMPLATE_JOB',
       completed_at = now(),
       locked_by = null,
       locked_until = null,
       updated_at = now()
 where legacy.template_id is null
   and legacy.status in ('queued', 'processing')
   and exists (
       select 1
         from public.meeting_notes_jobs as current
        where current.owner_id = legacy.owner_id
          and current.meeting_id = legacy.meeting_id
          and current.template_id = '00000000-0000-0000-0000-000000000001'::uuid
          and current.tone = legacy.tone
          and current.output_language = legacy.output_language
          and current.status in ('queued', 'processing')
   );

update public.meeting_notes_jobs
   set template_id = '00000000-0000-0000-0000-000000000001'::uuid
 where template_id is null
   and status in ('queued', 'processing', 'succeeded');

update public.meeting_artifacts
   set template_id = '00000000-0000-0000-0000-000000000001'::uuid
 where template_id is null
   and artifact_type = 'custom'
   and content->>'kind' = 'meeting_notes';

-- Ensure pre-existing queued/processing notes jobs enter the API-owned workflow.
insert into public.meeting_intelligence_workflows (notes_job_id, owner_id, meeting_id)
select job.id, job.owner_id, job.meeting_id
  from public.meeting_notes_jobs as job
 where job.status in ('queued', 'processing')
on conflict (notes_job_id) do nothing;

notify pgrst, 'reload schema';
