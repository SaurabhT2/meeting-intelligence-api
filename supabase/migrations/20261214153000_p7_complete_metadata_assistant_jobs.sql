-- Complete metadata-only assistant requests without invoking a language model.
create or replace function public.complete_meeting_assistant_metadata_job(
    p_job_id uuid,
    p_owner_id uuid,
    p_result jsonb
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_job_id is null or p_owner_id is null
       or p_result is null or jsonb_typeof(p_result) <> 'object' then
        raise exception 'Invalid metadata assistant result';
    end if;

    return query
    update public.meeting_assistant_jobs
       set status = 'succeeded',
           result = p_result,
           error_code = null,
           completed_at = now(),
           updated_at = now(),
           locked_by = null,
           locked_until = null
     where id = p_job_id
       and owner_id = p_owner_id
       and status = 'queued'
       and operation = 'ask'
    returning *;
end;
$$;

revoke all on function public.complete_meeting_assistant_metadata_job(uuid, uuid, jsonb)
    from public, anon, authenticated;
grant execute on function public.complete_meeting_assistant_metadata_job(uuid, uuid, jsonb)
    to service_role;
