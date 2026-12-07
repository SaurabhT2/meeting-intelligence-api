-- Narrow, auditable compensation for internal follow-up drafts.
-- This does not send, delete, or modify any external message.

create or replace function public.rollback_prepared_follow_up_draft(
    p_owner_id uuid,
    p_original_action_id uuid,
    p_compensation_action_id uuid,
    p_worker_id text,
    p_reason text
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $$
declare
    v_original public.workflow_actions%rowtype;
    v_compensation public.workflow_actions%rowtype;
begin
    if p_owner_id is null or p_original_action_id is null
       or p_compensation_action_id is null
       or p_worker_id is null or length(trim(p_worker_id)) < 3
       or p_reason is null or length(trim(p_reason)) < 3 then
        raise exception 'Rollback fields are required' using errcode='22023';
    end if;

    select * into v_original
      from public.workflow_actions
     where id=p_original_action_id and owner_id=p_owner_id
     for update;
    if not found then
        raise exception 'Original workflow action not found' using errcode='P0002';
    end if;
    if v_original.action_type <> 'prepare_follow_up_draft'
       or v_original.destination <> 'internal' then
        raise exception 'Only internal follow-up drafts can be rolled back by this worker'
            using errcode='55000';
    end if;
    if v_original.compensation_action_id is distinct from p_compensation_action_id then
        raise exception 'Compensation does not match the original action' using errcode='55000';
    end if;

    select * into v_compensation
      from public.workflow_actions
     where id=p_compensation_action_id
       and owner_id=p_owner_id
       and action_type='compensate_prepare_follow_up_draft'
       and destination='internal'
       and status='executing'
       and lease_owner=p_worker_id
       and payload->>'compensates_action_id'=p_original_action_id::text
     for update;
    if not found then
        raise exception 'Compensation action lease or ownership is invalid' using errcode='55000';
    end if;

    if v_original.status='rolled_back' then
        return jsonb_build_object(
            'status','rolled_back',
            'original_action_id',v_original.id,
            'compensation_action_id',p_compensation_action_id,
            'idempotent_replay',true
        );
    end if;
    if v_original.status <> 'succeeded' then
        raise exception 'Only succeeded internal drafts can be rolled back' using errcode='55000';
    end if;

    update public.workflow_actions
       set status='rolled_back',
           result=coalesce(result,'{}'::jsonb) || jsonb_build_object(
               'rollback',jsonb_build_object(
                   'status','rolled_back',
                   'reason',left(trim(p_reason),2000),
                   'compensation_action_id',p_compensation_action_id,
                   'rolled_back_at',now()
               )
           ),
           updated_at=now()
     where id=v_original.id and owner_id=p_owner_id;

    update public.workflow_runs
       set status='rolled_back',completed_at=now(),updated_at=now()
     where id=v_original.workflow_run_id and owner_id=p_owner_id;

    insert into public.workflow_audit_events(
        owner_id,workflow_run_id,action_id,event_type,actor_type,actor_id,details,evidence
    ) values (
        p_owner_id,v_original.workflow_run_id,v_original.id,'action.execution_rolled_back',
        'system',p_owner_id,
        jsonb_build_object(
            'worker_id',p_worker_id,
            'compensation_action_id',p_compensation_action_id,
            'reason',left(trim(p_reason),2000),
            'result_retained_for_audit',true
        ),
        v_original.evidence
    );

    return jsonb_build_object(
        'status','rolled_back',
        'original_action_id',v_original.id,
        'compensation_action_id',p_compensation_action_id,
        'result_retained_for_audit',true,
        'idempotent_replay',false
    );
end $$;

revoke all on function public.rollback_prepared_follow_up_draft(uuid,uuid,uuid,text,text)
    from public,anon,authenticated;
grant execute on function public.rollback_prepared_follow_up_draft(uuid,uuid,uuid,text,text)
    to service_role;
