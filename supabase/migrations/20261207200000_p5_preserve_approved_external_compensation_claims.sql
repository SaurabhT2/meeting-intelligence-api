-- Preserve generalized compensation claims after the Google Workspace worker allowlist.
-- Only approved, hash-bound actions are claimable. External compensation is eligible
-- only when it is linked from its succeeded original action and matches its destination.
-- Expired external compensation leases remain terminal/manual; they are never replayed.

create or replace function public.claim_workflow_action(p_worker_id text)
returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $$
declare
    v_action public.workflow_actions%rowtype;
    v_attempt public.workflow_action_attempts%rowtype;
    v_previous_worker text;
    v_expired_compensation public.workflow_actions%rowtype;
    v_original_id uuid;
begin
    if p_worker_id is null or length(trim(p_worker_id)) < 3 then
        raise exception 'Worker ID is required' using errcode='22023';
    end if;

    -- An expired external compensation lease is ambiguous: the provider may have
    -- applied the inverse before the worker lost its response. Never replay it.
    for v_expired_compensation in
        select candidate.*
          from public.workflow_actions candidate
         where candidate.status='executing'
           and candidate.lease_until < now()
           and candidate.destination <> 'internal'
           and candidate.action_type like 'compensate\_%' escape '\'
           and exists (
               select 1 from public.workflow_actions original
                where original.owner_id=candidate.owner_id
                  and original.id::text=candidate.payload->>'compensates_action_id'
                  and original.compensation_action_id=candidate.id
           )
         for update of candidate skip locked
    loop
        select original.id into v_original_id
          from public.workflow_actions original
         where original.owner_id=v_expired_compensation.owner_id
           and original.id::text=v_expired_compensation.payload->>'compensates_action_id';

        update public.workflow_action_attempts
           set status='failed',error_code='COMPENSATION_OUTCOME_UNKNOWN',
               error_message='External compensation lease expired; provider outcome requires reconciliation',
               completed_at=now()
         where action_id=v_expired_compensation.id
           and attempt_number=v_expired_compensation.attempt_count
           and status='started';

        update public.workflow_actions
           set status='failed',failure_code='COMPENSATION_OUTCOME_UNKNOWN',
               failure_message='External compensation lease expired; automatic replay blocked',
               lease_owner=null,lease_until=null,updated_at=now()
         where id=v_expired_compensation.id;

        if v_original_id is not null then
            with updated_original as (
                update public.workflow_actions
                   set result=coalesce(result,'{}'::jsonb) || jsonb_build_object(
                       'compensation',jsonb_build_object(
                           'status','manual_reconciliation_required',
                           'reason','External compensation lease expired; provider outcome is unknown',
                           'compensation_action_id',v_expired_compensation.id,
                           'recorded_at',now()
                       )
                   ),updated_at=now()
                 where id=v_original_id
                   and owner_id=v_expired_compensation.owner_id
                   and status='succeeded'
                   and result->'compensation'->>'status' is distinct from 'manual_reconciliation_required'
                returning *
            )
            insert into public.workflow_audit_events(
                owner_id,workflow_run_id,action_id,event_type,actor_type,actor_id,details,evidence
            )
            select owner_id,workflow_run_id,id,'action.compensation_manual_required',
                   'system',null,
                   jsonb_build_object(
                       'compensation_action_id',v_expired_compensation.id,
                       'reason','External compensation lease expired; provider outcome is unknown',
                       'automatic_replay_blocked',true
                   ),evidence
              from updated_original;
        end if;

        update public.workflow_runs
           set status='failed',failure_code='COMPENSATION_OUTCOME_UNKNOWN',
               failure_message='External compensation requires manual reconciliation',
               completed_at=now(),updated_at=now()
         where id=v_expired_compensation.workflow_run_id
           and owner_id=v_expired_compensation.owner_id;
    end loop;

    -- Ordinary external actions have the same ambiguous-outcome rule, but retain
    -- their provider-specific failure code and audit event.
    for v_action in
        select candidate.*
          from public.workflow_actions candidate
         where candidate.destination in ('email','calendar')
           and candidate.action_type not like 'compensate\_%' escape '\'
           and candidate.status='executing'
           and candidate.lease_until < now()
         for update of candidate skip locked
    loop
        v_previous_worker := v_action.lease_owner;
        update public.workflow_actions
           set status='failed',
               failure_code='EXTERNAL_ACTION_OUTCOME_UNKNOWN',
               failure_message='External provider outcome is unknown after worker lease expiry; reconcile before retrying.',
               lease_owner=null,lease_until=null,updated_at=now()
         where id=v_action.id;
        update public.workflow_runs
           set status='failed',
               failure_code='EXTERNAL_ACTION_OUTCOME_UNKNOWN',
               failure_message='External provider outcome is unknown after worker lease expiry; reconcile before retrying.',
               completed_at=now(),updated_at=now()
         where id=v_action.workflow_run_id and owner_id=v_action.owner_id;
        update public.workflow_action_attempts
           set status='failed',
               error_code='EXTERNAL_ACTION_OUTCOME_UNKNOWN',
               error_message='Worker lease expired; provider may already have accepted the request.',
               completed_at=now()
         where action_id=v_action.id
           and attempt_number=v_action.attempt_count
           and status='started';
        insert into public.workflow_audit_events(
            owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence
        ) values (
            v_action.owner_id,v_action.workflow_run_id,v_action.id,
            'action.external_outcome_unknown','system',
            jsonb_build_object('previous_worker',v_previous_worker,
                'attempt',v_action.attempt_count,'manual_reconciliation_required',true),
            v_action.evidence
        );
    end loop;

    select candidate.* into v_action
      from public.workflow_actions candidate
     where candidate.status='approved'
       and candidate.next_attempt_at<=now()
       and (candidate.lease_until is null or candidate.lease_until<now())
       and exists (
           select 1
             from public.workflow_approvals approval
            where approval.action_id=candidate.id
              and approval.owner_id=candidate.owner_id
              and approval.status='approved'
              and approval.approved_request_hash=lower(candidate.request_hash)
       )
       and (
           candidate.destination='internal'
           or (
               candidate.destination='email'
               and candidate.action_type='send_email'
           )
           or (
               candidate.destination='calendar'
               and candidate.action_type='create_calendar_event'
           )
           or (
               candidate.destination in ('email','calendar')
               and candidate.action_type like 'compensate\_%' escape '\'
               and exists (
                   select 1 from public.workflow_actions original
                    where original.owner_id=candidate.owner_id
                      and original.id::text=candidate.payload->>'compensates_action_id'
                      and original.compensation_action_id=candidate.id
                      and original.destination=candidate.destination
                      and candidate.action_type=left('compensate_' || original.action_type,120)
               )
           )
       )
     order by candidate.created_at asc
     for update of candidate skip locked
     limit 1;

    if not found then
        -- Internal leases are safe to reclaim; external provider outcomes are not.
        select candidate.* into v_action
          from public.workflow_actions candidate
         where candidate.destination='internal'
           and candidate.status='executing'
           and candidate.lease_until<now()
         order by candidate.created_at asc
         for update of candidate skip locked
         limit 1;
        if not found then return null; end if;

        v_previous_worker := v_action.lease_owner;
        update public.workflow_action_attempts
           set status='failed',error_code='WORKER_LEASE_EXPIRED',
               error_message='Worker lease expired before completion',completed_at=now()
         where action_id=v_action.id
           and attempt_number=v_action.attempt_count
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
end;
$$;

revoke all on function public.claim_workflow_action(text) from public,anon,authenticated;
grant execute on function public.claim_workflow_action(text) to service_role;
