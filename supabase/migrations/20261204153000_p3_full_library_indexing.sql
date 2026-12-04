-- P3-02/P3-08: durable, owner-scoped background indexing jobs.
alter table public.meeting_assistant_jobs
    add column if not exists operation text not null default 'ask'
    check (operation in ('ask', 'index'));

create or replace function public.enqueue_meeting_assistant_index_job(
    p_owner_id uuid,
    p_meeting_ids uuid[]
)
returns setof public.meeting_assistant_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_count integer;
    v_job public.meeting_assistant_jobs%rowtype;
begin
    if p_owner_id is null or p_meeting_ids is null
       or cardinality(p_meeting_ids) not between 1 and 20 then
        raise exception 'Invalid meeting assistant index payload';
    end if;

    select count(distinct meeting_id) into v_count
      from unnest(p_meeting_ids) as ids(meeting_id);
    if v_count <> cardinality(p_meeting_ids) then
        raise exception 'Duplicate meeting identifiers are not allowed';
    end if;

    select count(*) into v_count
      from public.meetings
     where owner_id = p_owner_id and id = any(p_meeting_ids);
    if v_count <> cardinality(p_meeting_ids) then
        raise exception 'One or more meetings are not owned by this user'
            using errcode = '42501';
    end if;

    insert into public.meeting_assistant_jobs (
        owner_id, meeting_ids, question, operation
    ) values (
        p_owner_id, p_meeting_ids, 'Index selected meetings', 'index'
    )
    returning * into v_job;
    return next v_job;
end;
$$;

revoke all on function public.enqueue_meeting_assistant_index_job(uuid, uuid[])
    from public, anon, authenticated;
grant execute on function public.enqueue_meeting_assistant_index_job(uuid, uuid[])
    to service_role;
