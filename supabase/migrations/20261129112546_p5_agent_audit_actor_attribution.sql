
create or replace function public.tag_agent_workflow_proposals()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_trigger_type text;
begin
    if new.event_type = 'action.proposed' and new.workflow_run_id is not null then
        select trigger_type into v_trigger_type
        from public.workflow_runs
        where id = new.workflow_run_id and owner_id = new.owner_id;
        if v_trigger_type = 'agent' then
            new.actor_type := 'agent';
            new.actor_id := null;
        end if;
    end if;
    return new;
end $$;

drop trigger if exists workflow_audit_agent_actor on public.workflow_audit_events;
create trigger workflow_audit_agent_actor
before insert on public.workflow_audit_events
for each row execute function public.tag_agent_workflow_proposals();
