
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
    v_run public.workflow_runs%rowtype;
    v_created jsonb;
    v_compensation_id uuid;
begin
    select * into v_original from public.workflow_actions
    where id=p_action_id and owner_id=p_owner_id for update;
    if not found then raise exception 'Workflow action not found' using errcode='P0002'; end if;
    if v_original.status <> 'succeeded' then
        raise exception 'Only succeeded actions can be compensated' using errcode='55000';
    end if;
    if v_original.compensation_action_id is not null then
        return jsonb_build_object(
            'status','already_proposed',
            'original_action_id',v_original.id,
            'compensation_action_id',v_original.compensation_action_id
        );
    end if;
    select * into v_run from public.workflow_runs
    where id=v_original.workflow_run_id and owner_id=p_owner_id;
    v_created := public.create_workflow_action(
        p_owner_id,
        'compensation',
        'user',
        p_action_type,
        p_destination,
        coalesce(p_payload,'{}'::jsonb),
        coalesce(p_evidence,v_original.evidence),
        v_run.source_meeting_id,
        v_run.source_commitment_id,
        v_run.source_decision_id,
        p_idempotency_key,
        p_request_hash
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

revoke all on function public.propose_workflow_compensation(
    uuid,uuid,text,text,jsonb,jsonb,text,text
) from public,anon,authenticated;
grant execute on function public.propose_workflow_compensation(
    uuid,uuid,text,text,jsonb,jsonb,text,text
) to service_role;
