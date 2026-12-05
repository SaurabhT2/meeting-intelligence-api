-- P1-21: preserve workflow and audit history when a source meeting is deleted.
-- Detach the source reference, cancel work that has not completed, and retain
-- workflow_runs/actions/approvals/audit rows for owner-visible historical review.

create or replace function public.delete_workflow_runs_for_meeting()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    -- Revoke outstanding approvals before cancelling their actions.
    update public.workflow_approvals as approval
       set status = 'revoked',
           decided_at = coalesce(approval.decided_at, now()),
           decision_reason = coalesce(approval.decision_reason, 'Source meeting deleted')
      from public.workflow_actions as action
      join public.workflow_runs as run
        on run.id = action.workflow_run_id and run.owner_id = action.owner_id
     where approval.action_id = action.id
       and approval.owner_id = action.owner_id
       and run.owner_id = old.owner_id
       and run.source_meeting_id = old.id
       and approval.status = 'pending';

    -- Stop any action that could still execute; completed history is untouched.
    update public.workflow_actions as action
       set status = 'cancelled',
           failure_code = coalesce(action.failure_code, 'SOURCE_MEETING_DELETED'),
           failure_message = coalesce(action.failure_message, 'Source meeting deleted'),
           updated_at = now()
      from public.workflow_runs as run
     where run.id = action.workflow_run_id
       and run.owner_id = action.owner_id
       and run.owner_id = old.owner_id
       and run.source_meeting_id = old.id
       and action.status in ('proposed', 'pending_approval', 'approved', 'executing');

    -- Keep the workflow and its audit foreign keys intact, but detach the deleted meeting.
    update public.workflow_runs as run
       set source_meeting_id = null,
           status = case
               when run.status in ('awaiting_approval', 'approved', 'running') then 'cancelled'
               else run.status
           end,
           failure_code = case
               when run.status in ('awaiting_approval', 'approved', 'running')
                   then coalesce(run.failure_code, 'SOURCE_MEETING_DELETED')
               else run.failure_code
           end,
           failure_message = case
               when run.status in ('awaiting_approval', 'approved', 'running')
                   then coalesce(run.failure_message, 'Source meeting deleted')
               else run.failure_message
           end,
           completed_at = case
               when run.status in ('awaiting_approval', 'approved', 'running')
                   then coalesce(run.completed_at, now())
               else run.completed_at
           end,
           updated_at = now()
     where run.owner_id = old.owner_id
       and run.source_meeting_id = old.id;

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
