-- Bind workflow approval to the immutable proposal hash.
-- A worker may only claim the exact proposal that the owner approved.
begin;

alter table public.workflow_approvals
    add column if not exists approved_request_hash text;

update public.workflow_approvals approval
   set approved_request_hash = lower(action.request_hash)
  from public.workflow_actions action
 where action.id = approval.action_id
   and action.owner_id = approval.owner_id
   and approval.status = 'approved'
   and approval.approved_request_hash is null;

do $constraint$
begin
    if not exists (
        select 1 from pg_constraint
        where conname = 'workflow_approvals_approved_request_hash_check'
          and conrelid = 'public.workflow_approvals'::regclass
    ) then
        alter table public.workflow_approvals
            add constraint workflow_approvals_approved_request_hash_check
            check (
                (status = 'approved' and approved_request_hash ~ '^[0-9a-f]{64}$')
                or (status <> 'approved' and approved_request_hash is null)
            ) not valid;
    end if;
end
$constraint$;

alter table public.workflow_approvals
    validate constraint workflow_approvals_approved_request_hash_check;

comment on column public.workflow_approvals.approved_request_hash is
    'SHA-256 request hash captured at approval time; must match the immutable workflow action proposal.';

create or replace function public.guard_workflow_action_proposal_immutable()
returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    if row(
        new.action_type, new.destination, new.payload, new.evidence,
        new.idempotency_key, new.request_hash
    ) is distinct from row(
        old.action_type, old.destination, old.payload, old.evidence,
        old.idempotency_key, old.request_hash
    ) then
        raise exception 'Workflow action proposal fields are immutable; create a new action to change the target or payload'
            using errcode = '55000';
    end if;
    return new;
end;
$$;

drop trigger if exists workflow_action_proposal_immutable on public.workflow_actions;
create trigger workflow_action_proposal_immutable
before update of action_type, destination, payload, evidence, idempotency_key, request_hash
on public.workflow_actions
for each row execute function public.guard_workflow_action_proposal_immutable();

create or replace function public.decide_workflow_approval(
    p_owner_id uuid,
    p_approval_id uuid,
    p_decision text,
    p_reason text default null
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

    select * into v_approval
      from public.workflow_approvals
     where id = p_approval_id and owner_id = p_owner_id
     for update;
    if not found then
        raise exception 'Workflow approval not found' using errcode = 'P0002';
    end if;
    if v_approval.status <> 'pending' then
        raise exception 'Workflow approval is no longer pending' using errcode = '55000';
    end if;

    select * into v_action
      from public.workflow_actions
     where id = v_approval.action_id and owner_id = p_owner_id
     for update;
    if not found or v_action.status <> 'pending_approval' then
        raise exception 'Workflow action is no longer pending approval' using errcode = '55000';
    end if;

    if v_approval.expires_at is not null and v_approval.expires_at <= now() then
        update public.workflow_approvals
           set status = 'expired', decided_at = now(),
               decision_reason = 'Approval expired', approved_request_hash = null
         where id = v_approval.id
         returning * into v_approval;

        update public.workflow_actions
           set status = 'cancelled', updated_at = now()
         where id = v_approval.action_id and owner_id = p_owner_id
         returning * into v_action;

        update public.workflow_runs
           set status = 'cancelled', updated_at = now()
         where id = v_action.workflow_run_id and owner_id = p_owner_id
         returning * into v_run;

        insert into public.workflow_audit_events (
            owner_id, workflow_run_id, action_id, approval_id, event_type,
            actor_type, details, evidence
        ) values (
            p_owner_id, v_run.id, v_action.id, v_approval.id, 'approval.expired',
            'system', jsonb_build_object('expired_at', v_approval.expires_at,
                'request_hash', v_action.request_hash), v_action.evidence
        );

        return jsonb_build_object('approval', to_jsonb(v_approval),
            'action', to_jsonb(v_action), 'run', to_jsonb(v_run));
    end if;

    v_next_status := case when p_decision = 'approved' then 'approved' else 'rejected' end;

    update public.workflow_approvals
       set status = v_next_status,
           decided_by = p_owner_id,
           decided_at = now(),
           decision_reason = nullif(trim(p_reason), ''),
           approved_request_hash = case
               when p_decision = 'approved' then lower(v_action.request_hash)
               else null
           end
     where id = v_approval.id
     returning * into v_approval;

    update public.workflow_actions
       set status = v_next_status, updated_at = now()
     where id = v_approval.action_id and owner_id = p_owner_id
     returning * into v_action;

    update public.workflow_runs
       set status = case when p_decision = 'approved' then 'approved' else 'cancelled' end,
           updated_at = now()
     where id = v_action.workflow_run_id and owner_id = p_owner_id
     returning * into v_run;

    insert into public.workflow_audit_events (
        owner_id, workflow_run_id, action_id, approval_id, event_type,
        actor_type, actor_id, details, evidence
    ) values (
        p_owner_id, v_run.id, v_action.id, v_approval.id,
        case when p_decision = 'approved' then 'approval.granted' else 'approval.rejected' end,
        'user', p_owner_id,
        jsonb_build_object('decision', p_decision,
            'reason', nullif(trim(p_reason), ''),
            'request_hash', v_action.request_hash),
        v_action.evidence
    );

    return jsonb_build_object('approval', to_jsonb(v_approval),
        'action', to_jsonb(v_action), 'run', to_jsonb(v_run));
end;
$$;

create or replace function public.claim_workflow_action(p_worker_id text)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_action public.workflow_actions%rowtype;
    v_attempt public.workflow_action_attempts%rowtype;
    v_previous_worker text;
begin
    if p_worker_id is null or length(trim(p_worker_id)) < 3 then
        raise exception 'Worker ID is required' using errcode = '22023';
    end if;

    select * into v_action
      from public.workflow_actions action
     where action.destination = 'internal'
       and exists (
            select 1
              from public.workflow_approvals approval
             where approval.action_id = action.id
               and approval.owner_id = action.owner_id
               and approval.status = 'approved'
               and approval.approved_request_hash = action.request_hash
       )
       and (
            (action.status = 'approved' and action.next_attempt_at <= now())
            or (action.status = 'executing' and action.lease_until < now())
       )
     order by action.created_at asc
     for update skip locked
     limit 1;

    if not found then
        return null;
    end if;

    if v_action.status = 'executing' then
        v_previous_worker := v_action.lease_owner;
        update public.workflow_action_attempts
           set status = 'failed',
               error_code = 'WORKER_LEASE_EXPIRED',
               error_message = 'Worker lease expired before completion',
               completed_at = now()
         where action_id = v_action.id
           and attempt_number = v_action.attempt_count
           and status = 'started';

        insert into public.workflow_audit_events (
            owner_id, workflow_run_id, action_id, event_type, actor_type, details, evidence
        ) values (
            v_action.owner_id, v_action.workflow_run_id, v_action.id, 'action.lease_expired',
            'system', jsonb_build_object('previous_worker', v_previous_worker,
                'attempt', v_action.attempt_count), v_action.evidence
        );
    end if;

    update public.workflow_actions
       set status = 'executing',
           attempt_count = attempt_count + 1,
           last_attempt_at = now(),
           lease_owner = p_worker_id,
           lease_until = now() + interval '5 minutes',
           updated_at = now()
     where id = v_action.id
     returning * into v_action;

    update public.workflow_runs
       set status = 'running',
           started_at = coalesce(started_at, now()),
           updated_at = now()
     where id = v_action.workflow_run_id and owner_id = v_action.owner_id;

    insert into public.workflow_action_attempts (
        owner_id, action_id, attempt_number, worker_id, status, request
    ) values (
        v_action.owner_id, v_action.id, v_action.attempt_count, p_worker_id, 'started',
        jsonb_build_object('action_type', v_action.action_type, 'destination', v_action.destination)
    ) returning * into v_attempt;

    insert into public.workflow_audit_events (
        owner_id, workflow_run_id, action_id, event_type, actor_type, details, evidence
    ) values (
        v_action.owner_id, v_action.workflow_run_id, v_action.id, 'action.execution_started',
        'system', jsonb_build_object('worker_id', p_worker_id, 'attempt', v_action.attempt_count),
        v_action.evidence
    );

    return jsonb_build_object('action', to_jsonb(v_action), 'attempt', to_jsonb(v_attempt));
end;
$$;

commit;
