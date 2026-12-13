-- Let the API workflow executor claim its exact notes job without racing another queue consumer.
create or replace function public.claim_meeting_notes_job_for_workflow(
    p_job_id uuid, p_worker_id text, p_lease_seconds integer default 300
)
returns setof public.meeting_notes_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_worker_id is null or char_length(p_worker_id) not between 1 and 128
       or p_lease_seconds not between 30 and 3600 then
        raise exception 'Invalid meeting-notes workflow lease';
    end if;

    return query
    update public.meeting_notes_jobs
       set status = 'processing',
           attempt_count = case when status = 'queued' then attempt_count + 1 else attempt_count end,
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
     where id = p_job_id
       and attempt_count < max_attempts
       and (
           status = 'queued' and available_at <= now()
           or status = 'processing' and (locked_by = p_worker_id or locked_until < now())
       )
    returning *;
end;
$$;

revoke all on function public.claim_meeting_notes_job_for_workflow(uuid, text, integer)
    from public, anon, authenticated;
grant execute on function public.claim_meeting_notes_job_for_workflow(uuid, text, integer)
    to service_role;
