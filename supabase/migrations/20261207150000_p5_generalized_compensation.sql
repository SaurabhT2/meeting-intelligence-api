-- Generalized, approval-gated compensation completion.
-- External inverses are never inferred: an adapter must confirm reversal, otherwise
-- the original action remains succeeded and is explicitly flagged for manual recovery.

create or replace function public.claim_workflow_action(p_worker_id text)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public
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

    select candidate.* into v_action
      from public.workflow_actions candidate
     where (
         candidate.destination='internal'
         or (
             candidate.action_type like 'compensate\_%' escape '\'
             and exists (
                 select 1 from public.workflow_actions original
                  where original.owner_id=candidate.owner_id
                    and original.id::text=candidate.payload->>'compensates_action_id'
                    and original.compensation_action_id=candidate.id
             )
         )
     )
       and (
         (candidate.status='approved' and candidate.next_attempt_at<=now())
         or (candidate.status='executing' and candidate.lease_until<now())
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

create or replace function public.complete_workflow_compensation(
    p_owner_id uuid,
    p_original_action_id uuid,
    p_compensation_action_id uuid,
    p_worker_id text,
    p_reason text,
    p_outcome text,
    p_result jsonb
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $$
declare
    v_original public.workflow_actions%rowtype;
    v_compensation public.workflow_actions%rowtype;
    v_status text;
begin
    if p_owner_id is null or p_original_action_id is null
       or p_compensation_action_id is null
       or p_worker_id is null or length(trim(p_worker_id)) < 3
       or p_reason is null or length(trim(p_reason)) < 3
       or p_outcome is null or p_outcome not in ('reversed','manual_required')
       or jsonb_typeof(coalesce(p_result,'{}'::jsonb)) <> 'object' then
        raise exception 'Compensation completion fields are invalid' using errcode='22023';
    end if;

    select * into v_original
      from public.workflow_actions
     where id=p_original_action_id and owner_id=p_owner_id
     for update;
    if not found then
        raise exception 'Original workflow action not found' using errcode='P0002';
    end if;

    select * into v_compensation
      from public.workflow_actions
     where id=p_compensation_action_id
       and owner_id=p_owner_id
       and status='executing'
       and lease_owner=p_worker_id
       and lease_until >= now()
       and payload->>'compensates_action_id'=p_original_action_id::text
     for update;
    if not found then
        raise exception 'Compensation action lease or ownership is invalid' using errcode='55000';
    end if;
    if v_original.compensation_action_id is distinct from p_compensation_action_id
       or v_compensation.action_type <> left('compensate_' || v_original.action_type,120)
       or v_compensation.destination <> v_original.destination then
        raise exception 'Compensation does not match the original action' using errcode='55000';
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
        raise exception 'Only succeeded actions can be compensated' using errcode='55000';
    end if;

    if v_original.result->'compensation'->>'status'='manual_reconciliation_required'
       and v_original.result->'compensation'->>'compensation_action_id'=p_compensation_action_id::text
       and p_outcome='manual_required' then
        return jsonb_build_object(
            'status','manual_reconciliation_required',
            'original_action_id',v_original.id,
            'compensation_action_id',p_compensation_action_id,
            'idempotent_replay',true,
            'original_action_preserved',true
        );
    end if;

    if p_outcome='reversed' then
        v_status := 'rolled_back';
        update public.workflow_actions
           set status='rolled_back',
               result=coalesce(result,'{}'::jsonb) || jsonb_build_object(
                   'compensation',jsonb_build_object(
                       'status','rolled_back',
                       'reason',left(trim(p_reason),2000),
                       'compensation_action_id',p_compensation_action_id,
                       'result',coalesce(p_result,'{}'::jsonb),
                       'completed_at',now()
                   )
               ),
               updated_at=now()
         where id=v_original.id and owner_id=p_owner_id;

        update public.workflow_runs
           set status='rolled_back',completed_at=now(),updated_at=now()
         where id=v_original.workflow_run_id and owner_id=p_owner_id;
    else
        v_status := 'manual_reconciliation_required';
        update public.workflow_actions
           set result=coalesce(result,'{}'::jsonb) || jsonb_build_object(
                   'compensation',jsonb_build_object(
                       'status',v_status,
                       'reason',left(trim(p_reason),2000),
                       'compensation_action_id',p_compensation_action_id,
                       'result',coalesce(p_result,'{}'::jsonb),
                       'recorded_at',now()
                   )
               ),
               updated_at=now()
         where id=v_original.id and owner_id=p_owner_id;
    end if;

    insert into public.workflow_audit_events(
        owner_id,workflow_run_id,action_id,event_type,actor_type,actor_id,details,evidence
    ) values (
        p_owner_id,v_original.workflow_run_id,v_original.id,
        case when p_outcome='reversed'
             then 'action.execution_rolled_back'
             else 'action.compensation_manual_required' end,
        'system',p_owner_id,
        jsonb_build_object(
            'worker_id',p_worker_id,
            'compensation_action_id',p_compensation_action_id,
            'reason',left(trim(p_reason),2000),
            'original_action_preserved',p_outcome='manual_required',
            'result',coalesce(p_result,'{}'::jsonb)
        ),
        v_original.evidence
    );

    return jsonb_build_object(
        'status',v_status,
        'original_action_id',v_original.id,
        'compensation_action_id',p_compensation_action_id,
        'original_action_preserved',p_outcome='manual_required',
        'idempotent_replay',false
    );
end $$;

create or replace function public.propose_workflow_compensation(
    p_owner_id uuid,
    p_action_id uuid,
    p_action_type text,
    p_destination text,
    p_payload jsonb,
    p_evidence jsonb,
    p_idempotency_key text,
    p_request_hash text
) returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $$
declare
    v_original public.workflow_actions%rowtype;
    v_previous_compensation public.workflow_actions%rowtype;
    v_run public.workflow_runs%rowtype;
    v_created jsonb;
    v_compensation_id uuid;
begin
    select * into v_original
      from public.workflow_actions
     where id=p_action_id and owner_id=p_owner_id
     for update;
    if not found then
        raise exception 'Workflow action not found' using errcode='P0002';
    end if;
    if v_original.status <> 'succeeded' then
        raise exception 'Only succeeded actions can be compensated' using errcode='55000';
    end if;
    if p_action_type <> left('compensate_' || v_original.action_type,120)
       or p_destination <> v_original.destination
       or p_payload->>'compensates_action_id' is distinct from p_action_id::text
       or length(trim(coalesce(p_payload->>'reason',''))) < 3 then
        raise exception 'Compensation proposal does not match its original action' using errcode='22023';
    end if;

    if v_original.compensation_action_id is not null then
        select * into v_previous_compensation
          from public.workflow_actions
         where id=v_original.compensation_action_id and owner_id=p_owner_id;
        if not found
           or v_previous_compensation.status <> 'failed'
           or v_original.result->'compensation'->>'status' is distinct from 'manual_reconciliation_required' then
            return jsonb_build_object(
                'status','already_proposed',
                'original_action_id',v_original.id,
                'compensation_action_id',v_original.compensation_action_id
            );
        end if;
        if p_idempotency_key = v_previous_compensation.idempotency_key then
            raise exception 'A new idempotency key is required after manual reconciliation'
                using errcode='22023';
        end if;
        insert into public.workflow_audit_events(
            owner_id,workflow_run_id,action_id,event_type,actor_type,actor_id,details,evidence
        ) values (
            p_owner_id,v_original.workflow_run_id,v_original.id,'action.compensation_reproposed',
            'user',p_owner_id,
            jsonb_build_object('previous_compensation_action_id',v_previous_compensation.id),
            v_original.evidence
        );
    end if;

    select * into v_run from public.workflow_runs
     where id=v_original.workflow_run_id and owner_id=p_owner_id;
    v_created := public.create_workflow_action(
        p_owner_id,'compensation','user',p_action_type,p_destination,
        coalesce(p_payload,'{}'::jsonb),coalesce(p_evidence,v_original.evidence),
        v_run.source_meeting_id,v_run.source_commitment_id,v_run.source_decision_id,
        p_idempotency_key,p_request_hash
    );
    v_compensation_id := (v_created->'action'->>'id')::uuid;
    update public.workflow_actions
       set compensation_action_id=v_compensation_id,updated_at=now()
     where id=v_original.id and owner_id=p_owner_id;
    insert into public.workflow_audit_events(
        owner_id,workflow_run_id,action_id,event_type,actor_type,actor_id,details,evidence
    ) values (
        p_owner_id,v_original.workflow_run_id,v_original.id,'action.compensation_proposed',
        'user',p_owner_id,
        jsonb_build_object('compensation_action_id',v_compensation_id),
        v_original.evidence
    );
    return jsonb_build_object(
        'status','pending_approval',
        'original_action_id',v_original.id,
        'compensation',v_created
    );
end $$;

revoke all on function public.complete_workflow_compensation(uuid,uuid,uuid,text,text,text,jsonb)
    from public,anon,authenticated;
grant execute on function public.complete_workflow_compensation(uuid,uuid,uuid,text,text,text,jsonb)
    to service_role;
