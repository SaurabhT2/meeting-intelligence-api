create or replace function public.enqueue_action_reminders()
returns integer language plpgsql security definer set search_path=pg_catalog,public
as $$
declare v_count integer := 0;
begin
    insert into public.notifications(owner_id,notification_type,title,body,payload,dedupe_key)
    select a.owner_id,
        case when a.due_date < d.local_day then 'commitment.overdue'
             when a.due_date = d.local_day then 'commitment.due_today'
             else 'commitment.due_soon' end,
        case when a.due_date < d.local_day then 'Overdue commitment'
             when a.due_date = d.local_day then 'Commitment due today'
             else 'Commitment due soon' end,
        a.text,
        jsonb_build_object('action_item_id',a.id,'meeting_id',a.meeting_id,'due_date',a.due_date,
            'assignee',a.assignee,'evidence_start_seconds',a.evidence_start_seconds),
        'action:' || a.id::text || ':day:' || d.local_day::text || ':due:' || a.due_date::text
    from public.action_items a
    left join public.notification_preferences p on p.owner_id=a.owner_id
    cross join lateral (select (now() at time zone coalesce(p.timezone,'UTC'))::date as local_day) d
    where a.status='open' and a.review_state='confirmed' and a.carried_to is null
      and a.due_date is not null and coalesce(p.reminders_enabled,true)
      and ((a.due_date >= d.local_day and (a.due_date-d.local_day)=any(coalesce(p.reminder_lead_days,array[1,0])))
        or (a.due_date < d.local_day and a.due_date >= d.local_day-30))
    on conflict(owner_id,dedupe_key) do nothing;
    get diagnostics v_count = row_count;
    return v_count;
end $$;

create or replace function public.claim_workflow_action(p_worker_id text)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public
as $$
declare v_action public.workflow_actions%rowtype; v_attempt public.workflow_action_attempts%rowtype;
begin
    if p_worker_id is null or length(trim(p_worker_id)) < 3 then
        raise exception 'Worker ID is required' using errcode='22023';
    end if;
    select * into v_action from public.workflow_actions
    where status='approved' and destination='internal'
      and next_attempt_at <= now() and (lease_until is null or lease_until < now())
    order by created_at asc for update skip locked limit 1;
    if not found then return null; end if;
    update public.workflow_actions set status='executing',attempt_count=attempt_count+1,
        last_attempt_at=now(),lease_owner=p_worker_id,lease_until=now()+interval '5 minutes',updated_at=now()
    where id=v_action.id returning * into v_action;
    insert into public.workflow_action_attempts(owner_id,action_id,attempt_number,worker_id,status,request)
    values(v_action.owner_id,v_action.id,v_action.attempt_count,p_worker_id,'started',
        jsonb_build_object('action_type',v_action.action_type,'destination',v_action.destination))
    returning * into v_attempt;
    insert into public.workflow_audit_events(owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence)
    values(v_action.owner_id,v_action.workflow_run_id,v_action.id,'action.execution_started','system',
        jsonb_build_object('worker_id',p_worker_id,'attempt',v_action.attempt_count),v_action.evidence);
    return jsonb_build_object('action',to_jsonb(v_action),'attempt',to_jsonb(v_attempt));
end $$;

create or replace function public.create_webhook_subscription(
    p_owner_id uuid,p_name text,p_target_url text,p_event_types text[],p_secret text
) returns jsonb language plpgsql security definer set search_path=pg_catalog,public,vault
as $$
declare v_secret_id uuid; v_row public.webhook_subscriptions%rowtype;
begin
    if p_target_url !~ '^https://' or p_name is null
       or length(trim(p_name)) not between 1 and 120 or p_secret is null
       or length(p_secret)<32 then
        raise exception 'Invalid webhook subscription' using errcode='22023';
    end if;
    v_secret_id := vault.create_secret(
        p_secret,'webhook-'||p_owner_id::text||'-'||gen_random_uuid()::text,
        'Meeting Intelligence webhook signing material'
    );
    insert into public.webhook_subscriptions(owner_id,name,target_url,secret_ref,event_types)
    values(p_owner_id,trim(p_name),p_target_url,v_secret_id,
        coalesce(nullif(p_event_types,'{}'),array['action.execution_succeeded']))
    returning * into v_row;
    return jsonb_build_object('subscription',jsonb_build_object(
        'id',v_row.id,'name',v_row.name,'target_url',v_row.target_url,
        'event_types',v_row.event_types,'enabled',v_row.enabled,'created_at',v_row.created_at),
        'secret',p_secret);
end $$;

create or replace function public.claim_webhook_delivery(p_worker_id text)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public,vault
as $$
declare v_delivery public.webhook_deliveries%rowtype; v_subscription public.webhook_subscriptions%rowtype;
        v_event public.workflow_audit_events%rowtype; v_secret text;
begin
    select d.* into v_delivery from public.webhook_deliveries d
    where d.status in ('queued','failed') and d.next_attempt_at<=now() and d.attempt_count<5
    order by d.created_at for update skip locked limit 1;
    if not found then return null; end if;
    update public.webhook_deliveries set status='delivering',attempt_count=attempt_count+1
      where id=v_delivery.id returning * into v_delivery;
    select * into v_subscription from public.webhook_subscriptions where id=v_delivery.subscription_id;
    select * into v_event from public.workflow_audit_events where id=v_delivery.event_id;
    select decrypted_secret into v_secret from vault.decrypted_secrets where id=v_subscription.secret_ref;
    return jsonb_build_object('delivery',to_jsonb(v_delivery),
        'subscription',jsonb_build_object('id',v_subscription.id,'target_url',v_subscription.target_url),
        'event',to_jsonb(v_event),'secret',v_secret);
end $$;

create or replace function public.complete_webhook_delivery(p_delivery_id uuid,p_status_code integer)
returns void language plpgsql security definer set search_path=pg_catalog,public
as $$
begin
    update public.webhook_deliveries set status='delivered',last_status_code=p_status_code,
        delivered_at=now(),last_error=null where id=p_delivery_id and status='delivering';
    if not found then raise exception 'Webhook delivery is not leased' using errcode='55000'; end if;
end $$;

create or replace function public.fail_webhook_delivery(
    p_delivery_id uuid,p_status_code integer,p_error text,p_retry boolean default true
) returns void language plpgsql security definer set search_path=pg_catalog,public
as $$
begin
    update public.webhook_deliveries set status='failed',
        last_status_code=p_status_code,last_error=left(p_error,2000),
        next_attempt_at=now()+make_interval(secs=>least(3600,30*power(2,attempt_count-1)::int))
    where id=p_delivery_id and status='delivering';
    if not found then raise exception 'Webhook delivery is not leased' using errcode='55000'; end if;
end $$;

create or replace function public.queue_webhook_deliveries()
returns trigger language plpgsql security definer set search_path=pg_catalog,public
as $$
begin
    insert into public.webhook_deliveries(owner_id,subscription_id,event_id)
    select new.owner_id,s.id,new.id
    from public.webhook_subscriptions s
    where s.owner_id=new.owner_id and s.enabled
      and (new.event_type=any(s.event_types) or '*'=any(s.event_types))
    on conflict(subscription_id,event_id) do nothing;
    return new;
end $$;

drop trigger if exists workflow_audit_webhook_delivery on public.workflow_audit_events;
create trigger workflow_audit_webhook_delivery
after insert on public.workflow_audit_events
for each row execute function public.queue_webhook_deliveries();

revoke all on function public.enqueue_action_reminders() from public,anon,authenticated;
revoke all on function public.claim_workflow_action(text) from public,anon,authenticated;
revoke all on function public.create_webhook_subscription(uuid,text,text,text[],text) from public,anon,authenticated;
revoke all on function public.claim_webhook_delivery(text) from public,anon,authenticated;
revoke all on function public.complete_webhook_delivery(uuid,integer) from public,anon,authenticated;
revoke all on function public.fail_webhook_delivery(uuid,integer,text,boolean) from public,anon,authenticated;
grant execute on function public.enqueue_action_reminders() to service_role;
grant execute on function public.claim_workflow_action(text) to service_role;
grant execute on function public.create_webhook_subscription(uuid,text,text,text[],text) to service_role;
grant execute on function public.claim_webhook_delivery(text) to service_role;
grant execute on function public.complete_webhook_delivery(uuid,integer) to service_role;
grant execute on function public.fail_webhook_delivery(uuid,integer,text,boolean) to service_role;

do $$ begin
    if exists(select 1 from pg_extension where extname='pg_cron') then
        perform cron.unschedule(jobid) from cron.job where jobname='p5-action-reminders';
        perform cron.schedule('p5-action-reminders','*/15 * * * *','select public.enqueue_action_reminders()');
    end if;
end $$;
