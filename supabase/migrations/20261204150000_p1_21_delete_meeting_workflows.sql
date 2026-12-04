-- P1-21: keep workflow-derived records consistent with meeting deletion.
-- workflow_runs.source_meeting_id is intentionally not a foreign key because
-- workflow history can be retained independently; however, workflows derived
-- from a deleted meeting must not retain orphaned source references or actions.

create or replace function public.delete_workflow_runs_for_meeting()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    delete from public.workflow_runs
     where owner_id = old.owner_id
       and source_meeting_id = old.id;
    return old;
end;
$$;

drop trigger if exists meetings_delete_workflow_runs on public.meetings;
create trigger meetings_delete_workflow_runs
before delete on public.meetings
for each row execute function public.delete_workflow_runs_for_meeting();

revoke all on function public.delete_workflow_runs_for_meeting()
    from public, anon, authenticated;
grant execute on function public.delete_workflow_runs_for_meeting()
    to service_role;
