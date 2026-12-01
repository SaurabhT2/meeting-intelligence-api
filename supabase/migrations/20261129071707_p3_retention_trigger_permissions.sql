create or replace function public.delete_assistant_jobs_for_meeting()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
begin
    delete from public.meeting_assistant_jobs
    where owner_id = old.owner_id
      and old.id = any(meeting_ids);
    return old;
end;
$$;

create or replace function public.delete_assistant_chunks_for_transcript()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
begin
    delete from public.meeting_assistant_chunks
    where owner_id = old.owner_id
      and meeting_id = old.meeting_id;
    return old;
end;
$$;
