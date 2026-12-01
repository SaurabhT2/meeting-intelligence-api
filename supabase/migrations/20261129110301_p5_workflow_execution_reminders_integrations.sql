-- Phase 5 workflow execution, reminders, integrations and notification foundation.
alter table public.workflow_actions
    add column if not exists attempt_count integer not null default 0,
    add column if not exists max_attempts integer not null default 3,
    add column if not exists next_attempt_at timestamptz not null default now(),
    add column if not exists last_attempt_at timestamptz,
    add column if not exists lease_owner text,
    add column if not exists lease_until timestamptz,
    add column if not exists compensation_action_id uuid references public.workflow_actions(id);

create table if not exists public.workflow_action_attempts (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    action_id uuid not null,
    attempt_number integer not null check (attempt_number > 0),
    worker_id text not null,
    status text not null check (status in ('started','succeeded','failed','retry_scheduled')),
    request jsonb not null default '{}'::jsonb,
    response jsonb,
    error_code text,
    error_message text,
    started_at timestamptz not null default now(),
    completed_at timestamptz,
    constraint workflow_action_attempts_action_owner_fkey
        foreign key (action_id, owner_id) references public.workflow_actions(id, owner_id) on delete cascade,
    constraint workflow_action_attempts_action_number_key unique (action_id, attempt_number)
);
create index if not exists workflow_action_attempts_owner_started_idx
    on public.workflow_action_attempts(owner_id, started_at desc);

create table if not exists public.notification_preferences (
    owner_id uuid primary key references auth.users(id) on delete cascade,
    timezone text not null default 'UTC',
    reminders_enabled boolean not null default true,
    push_enabled boolean not null default false,
    reminder_lead_days integer[] not null default array[1,0],
    updated_at timestamptz not null default now(),
    constraint notification_preferences_lead_days_check
        check (array_length(reminder_lead_days,1) between 1 and 5
            and reminder_lead_days <@ array[0,1,2,3,7]::integer[])
);
create table if not exists public.notifications (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    notification_type text not null,
    title text not null,
    body text not null,
    payload jsonb not null default '{}'::jsonb,
    dedupe_key text not null,
    status text not null default 'unread' check (status in ('unread','read','dismissed')),
    created_at timestamptz not null default now(),
    read_at timestamptz,
    constraint notifications_owner_dedupe_key unique(owner_id,dedupe_key)
);
create index if not exists notifications_owner_status_created_idx
    on public.notifications(owner_id,status,created_at desc);

create table if not exists public.push_subscriptions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    platform text not null check(platform in ('web','android','ios')),
    endpoint text not null,
    key_p256dh text,
    key_auth text,
    device_label text,
    enabled boolean not null default true,
    created_at timestamptz not null default now(),
    last_seen_at timestamptz not null default now(),
    constraint push_subscriptions_owner_endpoint_key unique(owner_id,endpoint)
);
create index if not exists push_subscriptions_owner_enabled_idx
    on public.push_subscriptions(owner_id,enabled);

create table if not exists public.integration_connections (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check(provider in
        ('google_calendar','microsoft_calendar','gmail','microsoft_outlook',
         'notion','asana','trello','jira','hubspot','salesforce','webhook','mcp')),
    status text not null default 'pending'
        check(status in ('pending','connected','expired','revoked','error')),
    granted_scopes text[] not null default '{}',
    external_account_id text,
    credential_secret_id uuid,
    metadata jsonb not null default '{}'::jsonb,
    connected_at timestamptz,
    updated_at timestamptz not null default now(),
    constraint integration_connections_owner_provider_account_key
        unique(owner_id,provider,external_account_id)
);
create index if not exists integration_connections_owner_provider_idx
    on public.integration_connections(owner_id,provider,status);

create table if not exists public.webhook_subscriptions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    name text not null check(char_length(name) between 1 and 120),
    target_url text not null check(target_url like 'https://%'),
    secret_ref uuid,
    event_types text[] not null default array['workflow.action.succeeded'],
    enabled boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create index if not exists webhook_subscriptions_owner_enabled_idx
    on public.webhook_subscriptions(owner_id,enabled);

create table if not exists public.webhook_deliveries (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    subscription_id uuid not null references public.webhook_subscriptions(id) on delete cascade,
    event_id uuid not null references public.workflow_audit_events(id) on delete cascade,
    status text not null default 'queued'
        check(status in ('queued','delivering','delivered','failed')),
    attempt_count integer not null default 0,
    next_attempt_at timestamptz not null default now(),
    last_status_code integer,
    last_error text,
    created_at timestamptz not null default now(),
    delivered_at timestamptz,
    constraint webhook_deliveries_subscription_event_key unique(subscription_id,event_id)
);

alter table public.workflow_action_attempts enable row level security;
alter table public.notification_preferences enable row level security;
alter table public.notifications enable row level security;
alter table public.push_subscriptions enable row level security;
alter table public.integration_connections enable row level security;
alter table public.webhook_subscriptions enable row level security;
alter table public.webhook_deliveries enable row level security;

drop policy if exists "Owners read workflow attempts" on public.workflow_action_attempts;
create policy "Owners read workflow attempts" on public.workflow_action_attempts
    for select to authenticated using ((select auth.uid()) = owner_id);
drop policy if exists "Owners manage notification preferences" on public.notification_preferences;
create policy "Owners manage notification preferences" on public.notification_preferences
    for all to authenticated using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
drop policy if exists "Owners read notifications" on public.notifications;
create policy "Owners read notifications" on public.notifications
    for select to authenticated using ((select auth.uid()) = owner_id);
drop policy if exists "Owners manage push subscriptions" on public.push_subscriptions;
create policy "Owners manage push subscriptions" on public.push_subscriptions
    for all to authenticated using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
drop policy if exists "Owners manage integrations" on public.integration_connections;
create policy "Owners manage integrations" on public.integration_connections
    for all to authenticated using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
drop policy if exists "Owners manage webhook subscriptions" on public.webhook_subscriptions;
create policy "Owners manage webhook subscriptions" on public.webhook_subscriptions
    for all to authenticated using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
drop policy if exists "Owners read webhook deliveries" on public.webhook_deliveries;
create policy "Owners read webhook deliveries" on public.webhook_deliveries
    for select to authenticated using ((select auth.uid()) = owner_id);

revoke all on public.workflow_action_attempts, public.notification_preferences,
    public.notifications, public.push_subscriptions, public.integration_connections,
    public.webhook_subscriptions, public.webhook_deliveries from anon, authenticated;
grant select on public.workflow_action_attempts, public.notifications,
    public.webhook_deliveries to authenticated;
grant select,insert,update,delete on public.notification_preferences,
    public.push_subscriptions, public.integration_connections,
    public.webhook_subscriptions to authenticated;
grant select,insert,update on public.workflow_action_attempts,
    public.notifications, public.webhook_deliveries to service_role;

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
      and a.due_date <= d.local_day + 1 and a.due_date >= d.local_day - 30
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
    where status='approved' and next_attempt_at <= now()
      and (lease_until is null or lease_until < now())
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

create or replace function public.complete_workflow_action(p_action_id uuid,p_worker_id text,p_result jsonb)
returns jsonb language plpgsql security definer set search_path=pg_catalog,public
as $$
declare v_action public.workflow_actions%rowtype; v_run public.workflow_runs%rowtype;
begin
    select * into v_action from public.workflow_actions
    where id=p_action_id and status='executing' and lease_owner=p_worker_id for update;
    if not found then raise exception 'Action lease not held by worker' using errcode='55000'; end if;
    update public.workflow_actions set status='succeeded',result=coalesce(p_result,'{}'::jsonb),
        lease_owner=null,lease_until=null,updated_at=now()
    where id=v_action.id returning * into v_action;
    update public.workflow_action_attempts set status='succeeded',response=coalesce(p_result,'{}'::jsonb),
        completed_at=now()
    where action_id=v_action.id and attempt_number=v_action.attempt_count and worker_id=p_worker_id;
    update public.workflow_runs set status='succeeded',result=coalesce(p_result,'{}'::jsonb),
        completed_at=now(),updated_at=now()
    where id=v_action.workflow_run_id returning * into v_run;
    insert into public.workflow_audit_events(owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence)
    values(v_action.owner_id,v_run.id,v_action.id,'action.execution_succeeded','system',
        jsonb_build_object('attempt',v_action.attempt_count,'result',p_result),v_action.evidence);
    return jsonb_build_object('action',to_jsonb(v_action),'run',to_jsonb(v_run));
end $$;

create or replace function public.fail_workflow_action(
    p_action_id uuid,p_worker_id text,p_error_code text,p_error_message text,p_retry boolean default true
) returns jsonb language plpgsql security definer set search_path=pg_catalog,public
as $$
declare v_action public.workflow_actions%rowtype; v_run public.workflow_runs%rowtype; v_retry boolean;
begin
    select * into v_action from public.workflow_actions
    where id=p_action_id and status='executing' and lease_owner=p_worker_id for update;
    if not found then raise exception 'Action lease not held by worker' using errcode='55000'; end if;
    v_retry := p_retry and v_action.attempt_count < v_action.max_attempts;
    update public.workflow_actions set status=case when v_retry then 'approved' else 'failed' end,
        failure_code=p_error_code,failure_message=left(p_error_message,2000),
        next_attempt_at=case when v_retry then now()+make_interval(secs=>least(3600,30*power(2,v_action.attempt_count-1)::int)) else next_attempt_at end,
        lease_owner=null,lease_until=null,updated_at=now()
    where id=v_action.id returning * into v_action;
    update public.workflow_action_attempts set status=case when v_retry then 'retry_scheduled' else 'failed' end,
        error_code=p_error_code,error_message=left(p_error_message,2000),completed_at=now()
    where action_id=v_action.id and attempt_number=v_action.attempt_count and worker_id=p_worker_id;
    update public.workflow_runs set status=case when v_retry then 'approved' else 'failed' end,
        failure_code=p_error_code,failure_message=left(p_error_message,2000),updated_at=now(),
        completed_at=case when v_retry then null else now() end
    where id=v_action.workflow_run_id returning * into v_run;
    insert into public.workflow_audit_events(owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence)
    values(v_action.owner_id,v_run.id,v_action.id,
        case when v_retry then 'action.retry_scheduled' else 'action.execution_failed' end,
        'system',jsonb_build_object('attempt',v_action.attempt_count,'error_code',p_error_code,
            'error_message',left(p_error_message,2000)),v_action.evidence);
    return jsonb_build_object('action',to_jsonb(v_action),'run',to_jsonb(v_run),'retry_scheduled',v_retry);
end $$;

revoke all on function public.enqueue_action_reminders() from public,anon,authenticated;
revoke all on function public.claim_workflow_action(text) from public,anon,authenticated;
revoke all on function public.complete_workflow_action(uuid,text,jsonb) from public,anon,authenticated;
revoke all on function public.fail_workflow_action(uuid,text,text,text,boolean) from public,anon,authenticated;
grant execute on function public.enqueue_action_reminders() to service_role;
grant execute on function public.claim_workflow_action(text) to service_role;
grant execute on function public.complete_workflow_action(uuid,text,jsonb) to service_role;
grant execute on function public.fail_workflow_action(uuid,text,text,text,boolean) to service_role;

do $$ begin
    if exists(select 1 from pg_extension where extname='pg_cron') then
        perform cron.unschedule(jobid) from cron.job where jobname='p5-action-reminders';
        perform cron.schedule('p5-action-reminders','*/15 * * * *','select public.enqueue_action_reminders()');
    end if;
end $$;
