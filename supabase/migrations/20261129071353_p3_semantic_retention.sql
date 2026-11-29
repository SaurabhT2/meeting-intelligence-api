create or replace function public.delete_assistant_chunks_for_transcript()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    delete from public.meeting_assistant_chunks
    where owner_id = old.owner_id
      and meeting_id = old.meeting_id;
    return old;
end;
$$;

drop trigger if exists transcripts_delete_assistant_chunks on public.transcripts;
create trigger transcripts_delete_assistant_chunks
before delete on public.transcripts
for each row execute function public.delete_assistant_chunks_for_transcript();
