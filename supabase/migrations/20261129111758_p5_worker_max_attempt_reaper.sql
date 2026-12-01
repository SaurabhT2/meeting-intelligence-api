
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

    for v_action in
        select * from public.workflow_actions
        where status='executing' and lease_until<now()
          and attempt_count>=max_attempts
        for update skip locked
    loop
        update public.workflow_action_attempts
           set status='failed',error_code='WORKER_LEASE_EXPIRED_MAX_ATTEMPTS',
               error_message='Worker lease expired after the maximum number of attempts',
               completed_at=now()
         where action_id=v_action.id and attempt_number=v_action.attempt_count
           and status='started';
        update public.workflow_actions
           set status='failed',failure_code='WORKER_LEASE_EXPIRED_MAX_ATTEMPTS',
               failure_message='Worker lease expired after the maximum number of attempts',
               lease_owner=null,lease_until=null,updated_at=now()
         where id=v_action.id returning * into v_action;
        update public.workflow_runs
           set status='failed',failure_code='WORKER_LEASE_EXPIRED_MAX_ATTEMPTS',
               failure_message='Worker lease expired after the maximum number of attempts',
               completed_at=now(),updated_at=now()
         where id=v_action.workflow_run_id and owner_id=v_action.owner_id;
        insert into public.workflow_audit_events(
            owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence
        ) values (
            v_action.owner_id,v_action.workflow_run_id,v_action.id,'action.execution_failed',
            'system',jsonb_build_object('attempt',v_action.attempt_count,
                'error_code','WORKER_LEASE_EXPIRED_MAX_ATTEMPTS'),v_action.evidence
        );
    end loop;

    select * into v_action
    from public.workflow_actions
    where destination='internal'
      and attempt_count<max_attempts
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

create or replace function public.claim_webhook_delivery(p_worker_id text)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public,vault
as $$
declare
    v_delivery public.webhook_deliveries%rowtype;
    v_subscription public.webhook_subscriptions%rowtype;
    v_event public.workflow_audit_events%rowtype;
    v_secret text;
begin
    if p_worker_id is null or length(trim(p_worker_id))<3 then
        raise exception 'Worker ID is required' using errcode='22023';
    end if;
    update public.webhook_deliveries
       set status='failed',next_attempt_at='infinity'::timestamptz,
           last_error='Delivery lease expired after the maximum number of attempts',
           lease_owner=null,lease_until=null
     where status='delivering' and lease_until<now() and attempt_count>=5;

    select d.* into v_delivery from public.webhook_deliveries d
    join public.webhook_subscriptions s on s.id=d.subscription_id and s.enabled
    where ((d.status in ('queued','failed') and d.next_attempt_at<=now())
        or (d.status='delivering' and d.lease_until<now()))
      and d.attempt_count<5
    order by d.created_at for update of d skip locked limit 1;
    if not found then return null; end if;
    update public.webhook_deliveries set status='delivering',
        attempt_count=attempt_count+1,lease_owner=p_worker_id,lease_until=now()+interval '2 minutes'
      where id=v_delivery.id returning * into v_delivery;
    select * into v_subscription from public.webhook_subscriptions where id=v_delivery.subscription_id;
    select * into v_event from public.workflow_audit_events where id=v_delivery.event_id;
    select decrypted_secret into v_secret from vault.decrypted_secrets where id=v_subscription.secret_ref;
    return jsonb_build_object('delivery',to_jsonb(v_delivery),
        'subscription',jsonb_build_object('id',v_subscription.id,'target_url',v_subscription.target_url),
        'event',to_jsonb(v_event),'secret',v_secret);
end $$;

revoke all on function public.claim_workflow_action(text) from public,anon,authenticated;
revoke all on function public.claim_webhook_delivery(text) from public,anon,authenticated;
grant execute on function public.claim_workflow_action(text) to service_role;
grant execute on function public.claim_webhook_delivery(text) to service_role;
