drop function if exists public.claim_meeting_assistant_job(text, integer);

create or replace function public.claim_meeting_assistant_job(
    p_owner_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 300
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_owner_id is null
       or p_worker_id is null
       or char_length(p_worker_id) not between 1 and 128
       or p_lease_seconds is null
       or p_lease_seconds not between 30 and 3600 then
        raise exception 'Invalid assistant worker scope or lease';
    end if;

    update public.meeting_assistant_jobs
       set status = 'failed',
           error_code = 'WORKER_LEASE_EXHAUSTED',
           completed_at = now(),
           updated_at = now(),
           locked_by = null,
           locked_until = null
     where owner_id = p_owner_id
       and status = 'processing'
       and locked_until < now()
       and attempt_count >= max_attempts;

    return query
    with candidate as (
        select id
        from public.meeting_assistant_jobs
        where owner_id = p_owner_id
          and attempt_count < max_attempts
          and (
              (status = 'queued' and available_at <= now())
              or (status = 'processing' and locked_until < now())
          )
        order by available_at, created_at
        for update skip locked
        limit 1
    )
    update public.meeting_assistant_jobs job
       set status = 'processing',
           attempt_count = job.attempt_count + 1,
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
      from candidate
     where job.id = candidate.id
       and job.owner_id = p_owner_id
    returning job.*;
end;
$$;

revoke all on function public.claim_meeting_assistant_job(uuid, text, integer)
    from public, anon, authenticated;
grant execute on function public.claim_meeting_assistant_job(uuid, text, integer)
    to service_role;
