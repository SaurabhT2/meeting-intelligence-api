-- Phase 5 foundation: durable workflow actions, approval gates and immutable audit events.
-- This migration deliberately creates proposals only; no external integration is executed.

create table if not exists public.workflow_runs (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    workflow_type text not null check (char_length(workflow_type) between 1 and 120),
    status text not null default 'awaiting_approval'
        check (status in ('awaiting_approval','approved','running','succeeded','failed','cancelled','rolled_back')),
    trigger_type text not null default 'user'
        check (trigger_type in ('user','meeting','commitment','decision','schedule','webhook','agent')),
    source_meeting_id uuid,
    source_commitment_id uuid,
    source_decision_id uuid,
    input jsonb not null default '{}'::jsonb,
    result jsonb,
    idempotency_key text not null check (char_length(idempotency_key) between 8 and 200),
    request_hash text not null check (char_length(request_hash) = 64),
    created_at timestamptz not null default now(),
    started_at timestamptz,
    completed_at timestamptz,
    updated_at timestamptz not null default now(),
    failure_code text,
    failure_message text,
    constraint workflow_runs_id_owner_id_key unique (id, owner_id),
    constraint workflow_runs_owner_idempotency_key unique (owner_id, idempotency_key)
);

create table if not exists public.workflow_actions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    workflow_run_id uuid not null,
    sequence_number integer not null default 1 check (sequence_number > 0),
    action_type text not null check (char_length(action_type) between 1 and 120),
    destination text not null default 'internal'
        check (destination in ('internal','email','calendar','task_manager','crm','webhook','mcp')),
    status text not null default 'pending_approval'
        check (status in ('proposed','pending_approval','approved','executing','succeeded','failed','cancelled','rolled_back','rejected')),
    payload jsonb not null default '{}'::jsonb,
    evidence jsonb not null default '[]'::jsonb,
    requires_approval boolean not null default true,
    idempotency_key text not null check (char_length(idempotency_key) between 8 and 200),
    request_hash text not null check (char_length(request_hash) = 64),
    result jsonb,
    failure_code text,
    failure_message text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint workflow_actions_id_owner_id_key unique (id, owner_id),
    constraint workflow_actions_run_owner_fkey
        foreign key (workflow_run_id, owner_id) references public.workflow_runs(id, owner_id) on delete cascade,
    constraint workflow_actions_run_sequence_key unique (workflow_run_id, sequence_number),
    constraint workflow_actions_owner_idempotency_key unique (owner_id, idempotency_key)
);

create table if not exists public.workflow_approvals (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    action_id uuid not null,
    status text not null default 'pending'
        check (status in ('pending','approved','rejected','expired','revoked')),
    requested_by uuid not null references auth.users(id),
    decided_by uuid references auth.users(id),
    decision_reason text,
    requested_at timestamptz not null default now(),
    decided_at timestamptz,
    expires_at timestamptz,
    constraint workflow_approvals_action_owner_fkey
        foreign key (action_id, owner_id) references public.workflow_actions(id, owner_id) on delete cascade,
    constraint workflow_approvals_action_key unique (action_id)
);

create table if not exists public.workflow_audit_events (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    workflow_run_id uuid,
    action_id uuid,
    approval_id uuid,
    event_type text not null check (char_length(event_type) between 1 and 120),
    actor_type text not null check (actor_type in ('user','agent','system')),
    actor_id uuid,
    details jsonb not null default '{}'::jsonb,
    evidence jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now(),
    constraint workflow_audit_run_owner_fkey
        foreign key (workflow_run_id, owner_id) references public.workflow_runs(id, owner_id) on delete cascade,
    constraint workflow_audit_action_owner_fkey
        foreign key (action_id, owner_id) references public.workflow_actions(id, owner_id) on delete cascade,
    constraint workflow_audit_approval_owner_fkey
        foreign key (approval_id) references public.workflow_approvals(id) on delete cascade
);

create index if not exists workflow_runs_owner_status_created_idx
    on public.workflow_runs(owner_id, status, created_at desc);
create index if not exists workflow_actions_owner_status_created_idx
    on public.workflow_actions(owner_id, status, created_at desc);
create index if not exists workflow_approvals_owner_status_requested_idx
    on public.workflow_approvals(owner_id, status, requested_at desc);
create index if not exists workflow_audit_owner_created_idx
    on public.workflow_audit_events(owner_id, created_at desc);
create index if not exists workflow_audit_action_created_idx
    on public.workflow_audit_events(action_id, created_at desc);

alter table public.workflow_runs enable row level security;
alter table public.workflow_actions enable row level security;
alter table public.workflow_approvals enable row level security;
alter table public.workflow_audit_events enable row level security;

drop policy if exists "Owners read workflow runs" on public.workflow_runs;
create policy "Owners read workflow runs" on public.workflow_runs
    for select to authenticated using ((select auth.uid()) = owner_id);
drop policy if exists "Owners read workflow actions" on public.workflow_actions;
create policy "Owners read workflow actions" on public.workflow_actions
    for select to authenticated using ((select auth.uid()) = owner_id);
drop policy if exists "Owners read workflow approvals" on public.workflow_approvals;
create policy "Owners read workflow approvals" on public.workflow_approvals
    for select to authenticated using ((select auth.uid()) = owner_id);
drop policy if exists "Owners read workflow audit" on public.workflow_audit_events;
create policy "Owners read workflow audit" on public.workflow_audit_events
    for select to authenticated using ((select auth.uid()) = owner_id);

revoke all on public.workflow_runs, public.workflow_actions, public.workflow_approvals,
    public.workflow_audit_events from anon, authenticated;
grant select on public.workflow_runs, public.workflow_actions, public.workflow_approvals,
    public.workflow_audit_events to authenticated;
grant select, insert, update, delete on public.workflow_runs, public.workflow_actions,
    public.workflow_approvals to service_role;
grant select, insert on public.workflow_audit_events to service_role;

create or replace function public.create_workflow_action(
    p_owner_id uuid,
    p_workflow_type text,
    p_trigger_type text,
    p_action_type text,
    p_destination text,
    p_payload jsonb,
    p_evidence jsonb,
    p_source_meeting_id uuid,
    p_source_commitment_id uuid,
    p_source_decision_id uuid,
    p_idempotency_key text,
    p_request_hash text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $$
declare
    v_run public.workflow_runs%rowtype;
    v_action public.workflow_actions%rowtype;
    v_approval public.workflow_approvals%rowtype;
begin
    if p_owner_id is null or p_workflow_type is null or p_action_type is null
       or p_idempotency_key is null or p_request_hash is null then
        raise exception 'Required workflow action fields are missing' using errcode = '22023';
    end if;
    if p_destination not in ('internal','email','calendar','task_manager','crm','webhook','mcp') then
        raise exception 'Unsupported workflow destination' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
    where owner_id = p_owner_id and idempotency_key = p_idempotency_key;
    if found then
        if v_run.request_hash <> p_request_hash then
            raise exception 'Idempotency key was reused with a different request' using errcode = '23505';
        end if;
        select * into v_action from public.workflow_actions
        where workflow_run_id = v_run.id and owner_id = p_owner_id limit 1;
        select * into v_approval from public.workflow_approvals
        where action_id = v_action.id and owner_id = p_owner_id;
        return jsonb_build_object('run', to_jsonb(v_run), 'action', to_jsonb(v_action),
            'approval', case when v_approval.id is null then null else to_jsonb(v_approval) end,
            'replayed', true);
    end if;

    insert into public.workflow_runs (
        owner_id, workflow_type, status, trigger_type, source_meeting_id,
        source_commitment_id, source_decision_id, input, idempotency_key, request_hash
    ) values (
        p_owner_id, p_workflow_type, 'awaiting_approval', coalesce(p_trigger_type,'user'),
        p_source_meeting_id, p_source_commitment_id, p_source_decision_id,
        coalesce(p_payload, '{}'::jsonb), p_idempotency_key, p_request_hash
    ) returning * into v_run;

    insert into public.workflow_actions (
        owner_id, workflow_run_id, sequence_number, action_type, destination, status,
        payload, evidence, requires_approval, idempotency_key, request_hash
    ) values (
        p_owner_id, v_run.id, 1, p_action_type, coalesce(p_destination,'internal'),
        'pending_approval', coalesce(p_payload, '{}'::jsonb), coalesce(p_evidence, '[]'::jsonb),
        true, p_idempotency_key, p_request_hash
    ) returning * into v_action;

    insert into public.workflow_approvals (owner_id, action_id, status, requested_by)
    values (p_owner_id, v_action.id, 'pending', p_owner_id)
    returning * into v_approval;

    insert into public.workflow_audit_events (
        owner_id, workflow_run_id, action_id, approval_id, event_type, actor_type, actor_id, details, evidence
    ) values (
        p_owner_id, v_run.id, v_action.id, v_approval.id, 'action.proposed',
        'user', p_owner_id,
        jsonb_build_object('workflow_type', p_workflow_type, 'action_type', p_action_type,
            'destination', p_destination, 'requires_approval', true),
        coalesce(p_evidence, '[]'::jsonb)
    );

    return jsonb_build_object('run', to_jsonb(v_run), 'action', to_jsonb(v_action),
        'approval', to_jsonb(v_approval), 'replayed', false);
end;
$$;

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

revoke all on function public.create_workflow_action(uuid,text,text,text,text,jsonb,jsonb,uuid,uuid,uuid,text,text)
    from public, anon, authenticated;
revoke all on function public.decide_workflow_approval(uuid,uuid,text,text)
    from public, anon, authenticated;
grant execute on function public.create_workflow_action(uuid,text,text,text,text,jsonb,jsonb,uuid,uuid,uuid,text,text)
    to service_role;
grant execute on function public.decide_workflow_approval(uuid,uuid,text,text)
    to service_role;
