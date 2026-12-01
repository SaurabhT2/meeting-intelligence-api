
create or replace function public.claim_workflow_action(p_worker_id text)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public
as $$
declare
    v_action public.workflow_actions%rowtype;
    v_attempt public.workflow_action_attempts%rowtype;
    v_previous_worker text;
begin
    if p_worker_id is null or length(trim(p_worker_id)) < 3 then
        raise exception 'Worker ID is required' using errcode='22023';
    end if;
    select * into v_action
    from public.workflow_actions
    where destination='internal'
      and (
        (status='approved' and next_attempt_at<=now())
        or (status='executing' and lease_until<now())
      )
    order by created_at asc
    for update skip locked
    limit 1;
    if not found then return null; end if;

    if v_action.status='executing' then
        v_previous_worker := v_action.lease_owner;
        update public.workflow_action_attempts
           set status='failed',error_code='WORKER_LEASE_EXPIRED',
               error_message='Worker lease expired before completion',completed_at=now()
         where action_id=v_action.id and attempt_number=v_action.attempt_count
           and status='started';
        insert into public.workflow_audit_events(
            owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence
        ) values (
            v_action.owner_id,v_action.workflow_run_id,v_action.id,'action.lease_expired',
            'system',jsonb_build_object('previous_worker',v_previous_worker,
                'attempt',v_action.attempt_count),v_action.evidence
        );
    end if;

    update public.workflow_actions
       set status='executing',attempt_count=attempt_count+1,
           last_attempt_at=now(),lease_owner=p_worker_id,
           lease_until=now()+interval '5 minutes',updated_at=now()
     where id=v_action.id returning * into v_action;

    update public.workflow_runs
       set status='running',started_at=coalesce(started_at,now()),updated_at=now()
     where id=v_action.workflow_run_id and owner_id=v_action.owner_id;

    insert into public.workflow_action_attempts(
        owner_id,action_id,attempt_number,worker_id,status,request
    ) values (
        v_action.owner_id,v_action.id,v_action.attempt_count,p_worker_id,'started',
        jsonb_build_object('action_type',v_action.action_type,'destination',v_action.destination)
    ) returning * into v_attempt;

    insert into public.workflow_audit_events(
        owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence
    ) values (
        v_action.owner_id,v_action.workflow_run_id,v_action.id,'action.execution_started',
        'system',jsonb_build_object('worker_id',p_worker_id,'attempt',v_action.attempt_count),
        v_action.evidence
    );
    return jsonb_build_object('action',to_jsonb(v_action),'attempt',to_jsonb(v_attempt));
end $$;

revoke all on function public.claim_workflow_action(text) from public,anon,authenticated;
grant execute on function public.claim_workflow_action(text) to service_role;
