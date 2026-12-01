alter table public.workflow_approvals
    add constraint workflow_approvals_id_owner_id_key unique (id, owner_id);
alter table public.workflow_audit_events
    drop constraint if exists workflow_audit_approval_owner_fkey;
alter table public.workflow_audit_events
    add constraint workflow_audit_approval_owner_fkey
    foreign key (approval_id, owner_id)
    references public.workflow_approvals(id, owner_id) on delete cascade;

create or replace function public.decide_workflow_approval(
    p_owner_id uuid,
    p_approval_id uuid,
    p_decision text,
    p_reason text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $$
declare
    v_approval public.workflow_approvals%rowtype;
    v_action public.workflow_actions%rowtype;
    v_run public.workflow_runs%rowtype;
    v_next_status text;
begin
    if p_decision not in ('approved','rejected') then
        raise exception 'Decision must be approved or rejected' using errcode = '22023';
    end if;
    select * into v_approval from public.workflow_approvals
    where id = p_approval_id and owner_id = p_owner_id for update;
    if not found then
        raise exception 'Workflow approval not found' using errcode = 'P0002';
    end if;
    if v_approval.status <> 'pending' then
        raise exception 'Workflow approval is no longer pending' using errcode = '55000';
    end if;

    if v_approval.expires_at is not null and v_approval.expires_at <= now() then
        update public.workflow_approvals
           set status = 'expired', decided_at = now(), decision_reason = 'Approval expired'
         where id = v_approval.id returning * into v_approval;
        update public.workflow_actions
           set status = 'cancelled', updated_at = now()
         where id = v_approval.action_id and owner_id = p_owner_id returning * into v_action;
        update public.workflow_runs
           set status = 'cancelled', updated_at = now()
         where id = v_action.workflow_run_id and owner_id = p_owner_id returning * into v_run;
        insert into public.workflow_audit_events (
            owner_id, workflow_run_id, action_id, approval_id, event_type,
            actor_type, details, evidence
        ) values (
            p_owner_id, v_run.id, v_action.id, v_approval.id, 'approval.expired',
            'system', jsonb_build_object('expired_at', v_approval.expires_at), v_action.evidence
        );
        return jsonb_build_object('approval', to_jsonb(v_approval),
            'action', to_jsonb(v_action), 'run', to_jsonb(v_run));
    end if;

    v_next_status := case when p_decision = 'approved' then 'approved' else 'rejected' end;
    update public.workflow_approvals
       set status = v_next_status, decided_by = p_owner_id, decided_at = now(),
           decision_reason = nullif(trim(p_reason), '')
     where id = v_approval.id returning * into v_approval;
    update public.workflow_actions
       set status = v_next_status, updated_at = now()
     where id = v_approval.action_id and owner_id = p_owner_id returning * into v_action;
    update public.workflow_runs
       set status = case when p_decision = 'approved' then 'approved' else 'cancelled' end,
           updated_at = now()
     where id = v_action.workflow_run_id and owner_id = p_owner_id returning * into v_run;
    insert into public.workflow_audit_events (
        owner_id, workflow_run_id, action_id, approval_id, event_type,
        actor_type, actor_id, details, evidence
    ) values (
        p_owner_id, v_run.id, v_action.id, v_approval.id,
        case when p_decision = 'approved' then 'approval.granted' else 'approval.rejected' end,
        'user', p_owner_id,
        jsonb_build_object('decision', p_decision, 'reason', nullif(trim(p_reason), '')),
        v_action.evidence
    );
    return jsonb_build_object('approval', to_jsonb(v_approval), 'action', to_jsonb(v_action),
        'run', to_jsonb(v_run));
end;
$$;
