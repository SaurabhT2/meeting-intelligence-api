
alter table public.webhook_deliveries
    add column if not exists lease_owner text,
    add column if not exists lease_until timestamptz;

create or replace function public.claim_webhook_delivery(p_worker_id text)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public,vault
as $$
declare v_delivery public.webhook_deliveries%rowtype; v_subscription public.webhook_subscriptions%rowtype;
        v_event public.workflow_audit_events%rowtype; v_secret text;
begin
    if p_worker_id is null or length(trim(p_worker_id))<3 then
        raise exception 'Worker ID is required' using errcode='22023';
    end if;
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

create or replace function public.complete_webhook_delivery(
    p_delivery_id uuid,p_worker_id text,p_status_code integer
) returns void language plpgsql security definer set search_path=pg_catalog,public
as $$
begin
    update public.webhook_deliveries set status='delivered',last_status_code=p_status_code,
        delivered_at=now(),last_error=null,lease_owner=null,lease_until=null
    where id=p_delivery_id and status='delivering' and lease_owner=p_worker_id;
    if not found then raise exception 'Webhook delivery lease not held by worker' using errcode='55000'; end if;
end $$;

create or replace function public.fail_webhook_delivery(
    p_delivery_id uuid,p_worker_id text,p_status_code integer,p_error text,p_retry boolean default true
) returns void language plpgsql security definer set search_path=pg_catalog,public
as $$
begin
    update public.webhook_deliveries set status='failed',
        last_status_code=p_status_code,last_error=left(p_error,2000),
        next_attempt_at=case when p_retry and attempt_count<5
            then now()+make_interval(secs=>least(3600,30*power(2,attempt_count-1)::int))
            else 'infinity'::timestamptz end,
        lease_owner=null,lease_until=null
    where id=p_delivery_id and status='delivering' and lease_owner=p_worker_id;
    if not found then raise exception 'Webhook delivery lease not held by worker' using errcode='55000'; end if;
end $$;

revoke all on function public.claim_webhook_delivery(text) from public,anon,authenticated;
revoke all on function public.complete_webhook_delivery(uuid,text,integer) from public,anon,authenticated;
revoke all on function public.fail_webhook_delivery(uuid,text,integer,text,boolean) from public,anon,authenticated;
grant execute on function public.claim_webhook_delivery(text) to service_role;
grant execute on function public.complete_webhook_delivery(uuid,text,integer) to service_role;
grant execute on function public.fail_webhook_delivery(uuid,text,integer,text,boolean) to service_role;
