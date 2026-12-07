-- Transactional Phase 5 workflow-control-plane acceptance suite.
-- Run only against the isolated local or dedicated non-production Supabase database.
-- Every fixture write is rolled back.
begin;

select set_config('app.test_owner_id', :'owner_id', true);
select set_config('app.test_other_owner_id', :'other_owner_id', true);

do $acceptance$
declare
    v_owner uuid := current_setting('app.test_owner_id')::uuid;
    v_other uuid := current_setting('app.test_other_owner_id')::uuid;
    v_evidence jsonb := jsonb_build_array(jsonb_build_object('source','acceptance','ref','AT-P5'));
    v_payload jsonb := jsonb_build_object('draft','AT P5 exact approved payload');
    v_first jsonb;
    v_replay jsonb;
    v_approved jsonb;
    v_rejected jsonb;
    v_expired jsonb;
    v_pending jsonb;
    v_claim jsonb;
    v_reclaim jsonb;
    v_completed jsonb;
    v_compensation jsonb;
    v_compensation_approval jsonb;
    v_rollback jsonb;
    v_compensation_action_id uuid;
    v_external_original jsonb;
    v_external_compensation jsonb;
    v_external_original_id uuid;
    v_external_compensation_id uuid;
    v_calendar_original jsonb;
    v_calendar_compensation jsonb;
    v_calendar_original_id uuid;
    v_calendar_compensation_id uuid;
    v_lease_original jsonb;
    v_lease_compensation jsonb;
    v_lease_original_id uuid;
    v_lease_compensation_id uuid;
    v_action_id uuid;
    v_approval_id uuid;
    v_request_hash text;
    v_count integer;
    v_meeting_id uuid := gen_random_uuid();
    v_delete_run_id uuid;
    v_delete_action_id uuid;
    v_delete_approval_id uuid;
    v_delete_audit_count integer;
    v_deleted_workflow jsonb;
    v_table text;
    v_rls_enabled boolean;
    v_external jsonb;
    v_email_action_id uuid;
    v_calendar_action_id uuid;
    v_ambiguous_action_id uuid;

begin
    if v_owner = v_other
       or not exists (select 1 from auth.users where id = v_owner)
       or not exists (select 1 from auth.users where id = v_other) then
        raise exception 'AT-P5-000: two distinct synthetic auth.users identities are required';
    end if;

    if exists (
        select 1 from public.workflow_actions
        where destination = 'internal' and status in ('approved','executing')
    ) then
        raise exception 'AT-P5-000: local acceptance DB must not contain pre-existing eligible internal workflow actions';
    end if;

    v_request_hash := repeat('a',64);
    v_first := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','prepare_follow_up_draft','internal',
        v_payload,v_evidence,null,null,null,'at-p5-idempotency-0001',v_request_hash
    );
    v_replay := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','prepare_follow_up_draft','internal',
        v_payload,v_evidence,null,null,null,'at-p5-idempotency-0001',v_request_hash
    );
    if coalesce((v_first->>'replayed')::boolean,true)
       or not coalesce((v_replay->>'replayed')::boolean,false)
       or v_first->'action'->>'id' is distinct from v_replay->'action'->>'id' then
        raise exception 'AT-P5-001: same idempotency key/hash did not replay the original action';
    end if;

    begin
        perform public.create_workflow_action(
            v_owner,'meeting_follow_up','user','prepare_follow_up_draft','internal',
            jsonb_build_object('draft','changed payload'),v_evidence,null,null,null,
            'at-p5-idempotency-0001',repeat('b',64)
        );
        raise exception 'AT-P5-002: changed request hash reused an idempotency key';
    exception when unique_violation then
        null;
    end;

    v_request_hash := repeat('c',64);
    v_approved := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','prepare_follow_up_draft','internal',
        v_payload,v_evidence,null,null,null,'at-p5-approval-0001',v_request_hash
    );
    v_action_id := (v_approved->'action'->>'id')::uuid;
    v_approval_id := (v_approved->'approval'->>'id')::uuid;
    v_approved := public.decide_workflow_approval(v_owner,v_approval_id,'approved','AT-P5 approved');
    if v_approved->'approval'->>'status' <> 'approved'
       or v_approved->'approval'->>'approved_request_hash' <> v_request_hash then
        raise exception 'AT-P5-003: approval did not bind the exact request hash';
    end if;

    begin
        update public.workflow_actions
           set payload = payload || jsonb_build_object('tampered',true)
         where id = v_action_id;
        raise exception 'AT-P5-004: approved proposal payload mutation was accepted';
    exception when sqlstate '55000' then
        null;
    end;

    v_claim := public.claim_workflow_action('at-p5-worker-a');
    if v_claim is null or (v_claim->'action'->>'id')::uuid <> v_action_id
       or v_claim->'action'->>'status' <> 'executing'
       or (v_claim->'action'->>'attempt_count')::integer <> 1 then
        raise exception 'AT-P5-005: approved internal action was not claimed correctly';
    end if;

    update public.workflow_actions
       set lease_until = now() - interval '1 minute'
     where id = v_action_id;
    v_reclaim := public.claim_workflow_action('at-p5-worker-b');
    if v_reclaim is null or (v_reclaim->'action'->>'id')::uuid <> v_action_id
       or v_reclaim->'action'->>'lease_owner' <> 'at-p5-worker-b'
       or (v_reclaim->'action'->>'attempt_count')::integer <> 2 then
        raise exception 'AT-P5-006: expired worker lease was not safely reclaimed';
    end if;
    select count(*) into v_count
      from public.workflow_action_attempts
     where action_id = v_action_id and attempt_number = 1
       and status = 'failed' and error_code = 'WORKER_LEASE_EXPIRED';
    if v_count <> 1 then
        raise exception 'AT-P5-006: expired attempt was not marked failed with fencing evidence';
    end if;

    begin
        perform public.complete_workflow_action(v_action_id,'at-p5-worker-a',jsonb_build_object('ok',true));
        raise exception 'AT-P5-007: stale worker completed an action after lease takeover';
    exception when sqlstate '55000' then
        null;
    end;
    v_completed := public.complete_workflow_action(
        v_action_id,
        'at-p5-worker-b',
        jsonb_build_object('ok',true,'draft','AT P5 exact approved payload')
    );
    if v_completed->'action'->>'status' <> 'succeeded'
       or v_completed->'run'->>'status' <> 'succeeded' then
        raise exception 'AT-P5-007: current lease owner could not complete action';
    end if;
    -- A completed internal draft can be revoked only through its separately approved compensation.
    v_compensation := public.propose_workflow_compensation(
        v_owner,
        v_action_id,
        'compensate_prepare_follow_up_draft',
        'internal',
        jsonb_build_object(
            'compensates_action_id',v_action_id,
            'reason','AT-P5 rollback: draft is no longer required'
        ),
        v_evidence,
        'at-p5-compensation-0001',
        repeat('7',64)
    );
    if v_compensation->>'status' <> 'pending_approval' then
        raise exception 'AT-P5-015: internal draft compensation was not proposed for approval';
    end if;
    v_compensation_approval := v_compensation->'compensation'->'approval';
    v_compensation_action_id := (v_compensation->'compensation'->'action'->>'id')::uuid;
    perform public.decide_workflow_approval(
        v_owner,(v_compensation_approval->>'id')::uuid,'approved','AT-P5 rollback approved'
    );
    v_claim := public.claim_workflow_action('at-p5-rollback-worker');
    if v_claim is null
       or (v_claim->'action'->>'id')::uuid <> v_compensation_action_id then
        raise exception 'AT-P5-015: approved compensation was not claimed by the internal worker';
    end if;
    v_rollback := public.rollback_prepared_follow_up_draft(
        v_owner,v_action_id,v_compensation_action_id,'at-p5-rollback-worker',
        'AT-P5 rollback: draft is no longer required'
    );
    if v_rollback->>'status' <> 'rolled_back'
       or coalesce((v_rollback->>'result_retained_for_audit')::boolean,false) is not true then
        raise exception 'AT-P5-015: draft rollback did not return an auditable result';
    end if;
    v_rollback := public.rollback_prepared_follow_up_draft(
        v_owner,v_action_id,v_compensation_action_id,'at-p5-rollback-worker',
        'AT-P5 rollback: draft is no longer required'
    );
    if coalesce((v_rollback->>'idempotent_replay')::boolean,false) is not true then
        raise exception 'AT-P5-015: repeated rollback was not idempotent';
    end if;
    if not exists (
        select 1 from public.workflow_actions
         where id=v_action_id and status='rolled_back'
           and result->>'draft'='AT P5 exact approved payload'
           and result->'rollback'->>'status'='rolled_back'
    ) then
        raise exception 'AT-P5-015: original draft was not marked rolled back with its evidence retained';
    end if;
    if not exists (
        select 1 from public.workflow_audit_events
         where action_id=v_action_id and event_type='action.execution_rolled_back'
    ) then
        raise exception 'AT-P5-015: rollback audit event is missing';
    end if;
    perform public.complete_workflow_action(
        v_compensation_action_id,'at-p5-rollback-worker',
        jsonb_build_object('status','rolled_back','original_action_id',v_action_id)
    );
    -- External actions are only rolled back after a provider adapter confirms the inverse.
    v_external_original := public.create_workflow_action(
        v_owner,'email_delivery','user','send_email','email',
        jsonb_build_object('to','synthetic@example.invalid','subject','Acceptance fixture'),
        v_evidence,null,null,null,'at-p5-external-email-0001',repeat('8',64)
    );
    v_external_original_id := (v_external_original->'action'->>'id')::uuid;
    update public.workflow_actions
       set status='succeeded',result=jsonb_build_object('provider_message_id','synthetic-message-1')
     where id=v_external_original_id and owner_id=v_owner;
    update public.workflow_runs
       set status='succeeded',completed_at=now()
     where id=(v_external_original->'run'->>'id')::uuid and owner_id=v_owner;

    v_external_compensation := public.propose_workflow_compensation(
        v_owner,v_external_original_id,'compensate_send_email','email',
        jsonb_build_object(
            'compensates_action_id',v_external_original_id,
            'reason','AT-P5: sent email cannot be recalled'
        ),v_evidence,'at-p5-external-email-comp-0001',repeat('1',64)
    );
    v_external_compensation_id :=
        (v_external_compensation->'compensation'->'action'->>'id')::uuid;
    perform public.decide_workflow_approval(
        v_owner,
        (v_external_compensation->'compensation'->'approval'->>'id')::uuid,
        'approved','AT-P5 manual recovery approved'
    );
    v_claim := public.claim_workflow_action('at-p5-external-comp-worker');
    if v_claim is null
       or (v_claim->'action'->>'id')::uuid <> v_external_compensation_id then
        raise exception 'AT-P5-016: approved external compensation was not claimable';
    end if;
    v_rollback := public.complete_workflow_compensation(
        v_owner,v_external_original_id,v_external_compensation_id,
        'at-p5-external-comp-worker','AT-P5: sent email cannot be recalled',
        'manual_required',jsonb_build_object('adapter_configured',false)
    );
    if v_rollback->>'status' <> 'manual_reconciliation_required'
       or coalesce((v_rollback->>'original_action_preserved')::boolean,false) is not true
       or not exists (
           select 1 from public.workflow_actions
            where id=v_external_original_id and status='succeeded'
              and result->'compensation'->>'status'='manual_reconciliation_required'
       ) then
        raise exception 'AT-P5-016: irreversible external action was falsely marked rolled back';
    end if;
    if not exists (
        select 1 from public.workflow_audit_events
         where action_id=v_external_original_id
           and event_type='action.compensation_manual_required'
    ) then
        raise exception 'AT-P5-016: manual reconciliation audit event is missing';
    end if;
    perform public.fail_workflow_action(
        v_external_compensation_id,'at-p5-external-comp-worker',
        'COMPENSATION_MANUAL_REQUIRED',
        'Provider action is irreversible; manual recovery required',false
    );

    -- A later approved compensation may be proposed after the prior attempt is explicitly manual.
    v_external_compensation := public.propose_workflow_compensation(
        v_owner,v_external_original_id,'compensate_send_email','email',
        jsonb_build_object(
            'compensates_action_id',v_external_original_id,
            'reason','AT-P5: follow-up recovery review'
        ),v_evidence,'at-p5-external-email-comp-0002',repeat('2',64)
    );
    if v_external_compensation->>'status' <> 'pending_approval'
       or (v_external_compensation->'compensation'->'action'->>'id')::uuid
          = v_external_compensation_id then
        raise exception 'AT-P5-017: manual recovery did not permit a separately approved compensation retry';
    end if;

    -- Provider-confirmed inverses may transition the original action to rolled_back.
    v_calendar_original := public.create_workflow_action(
        v_owner,'calendar_event_creation','user','create_calendar_event','calendar',
        jsonb_build_object('title','Synthetic acceptance event'),
        v_evidence,null,null,null,'at-p5-calendar-original-0001',repeat('3',64)
    );
    v_calendar_original_id := (v_calendar_original->'action'->>'id')::uuid;
    update public.workflow_actions
       set status='succeeded',result=jsonb_build_object('provider_event_id','synthetic-event-1')
     where id=v_calendar_original_id and owner_id=v_owner;
    update public.workflow_runs
       set status='succeeded',completed_at=now()
     where id=(v_calendar_original->'run'->>'id')::uuid and owner_id=v_owner;
    v_calendar_compensation := public.propose_workflow_compensation(
        v_owner,v_calendar_original_id,'compensate_create_calendar_event','calendar',
        jsonb_build_object(
            'compensates_action_id',v_calendar_original_id,
            'reason','AT-P5: synthetic calendar event should be removed'
        ),v_evidence,'at-p5-calendar-comp-0001',repeat('4',64)
    );
    v_calendar_compensation_id :=
        (v_calendar_compensation->'compensation'->'action'->>'id')::uuid;
    perform public.decide_workflow_approval(
        v_owner,
        (v_calendar_compensation->'compensation'->'approval'->>'id')::uuid,
        'approved','AT-P5 confirmed inverse approved'
    );
    v_claim := public.claim_workflow_action('at-p5-calendar-comp-worker');
    if v_claim is null
       or (v_claim->'action'->>'id')::uuid <> v_calendar_compensation_id then
        raise exception 'AT-P5-018: provider compensation was not claimable';
    end if;
    v_rollback := public.complete_workflow_compensation(
        v_owner,v_calendar_original_id,v_calendar_compensation_id,
        'at-p5-calendar-comp-worker','AT-P5: remove synthetic calendar event',
        'reversed',jsonb_build_object('provider_operation_id','synthetic-delete-1')
    );
    if v_rollback->>'status' <> 'rolled_back'
       or not exists (
           select 1 from public.workflow_actions
            where id=v_calendar_original_id and status='rolled_back'
              and result->'compensation'->'result'->>'provider_operation_id'='synthetic-delete-1'
       ) then
        raise exception 'AT-P5-018: provider-confirmed inverse did not roll back the original action';
    end if;
    perform public.complete_workflow_action(
        v_calendar_compensation_id,'at-p5-calendar-comp-worker',
        jsonb_build_object('status','rolled_back','original_action_id',v_calendar_original_id)
    );

    -- Expired external compensation leases are terminal manual-recovery events, not retries.
    v_lease_original := public.create_workflow_action(
        v_owner,'webhook_side_effect','user','register_external_webhook','webhook',
        jsonb_build_object('target','https://hooks.example.invalid'),
        v_evidence,null,null,null,'at-p5-lease-original-0001',repeat('5',64)
    );
    v_lease_original_id := (v_lease_original->'action'->>'id')::uuid;
    update public.workflow_actions
       set status='succeeded',result=jsonb_build_object('provider_reference','synthetic-hook-1')
     where id=v_lease_original_id and owner_id=v_owner;
    update public.workflow_runs
       set status='succeeded',completed_at=now()
     where id=(v_lease_original->'run'->>'id')::uuid and owner_id=v_owner;
    v_lease_compensation := public.propose_workflow_compensation(
        v_owner,v_lease_original_id,'compensate_register_external_webhook','webhook',
        jsonb_build_object(
            'compensates_action_id',v_lease_original_id,
            'reason','AT-P5: unregister synthetic webhook'
        ),v_evidence,'at-p5-lease-comp-0001',repeat('6',64)
    );
    v_lease_compensation_id :=
        (v_lease_compensation->'compensation'->'action'->>'id')::uuid;
    perform public.decide_workflow_approval(
        v_owner,
        (v_lease_compensation->'compensation'->'approval'->>'id')::uuid,
        'approved','AT-P5 external lease expiry approved'
    );
    v_claim := public.claim_workflow_action('at-p5-lease-worker');
    if v_claim is null
       or (v_claim->'action'->>'id')::uuid <> v_lease_compensation_id then
        raise exception 'AT-P5-019: external compensation was not claimable';
    end if;
    update public.workflow_actions
       set lease_until=now()-interval '1 minute'
     where id=v_lease_compensation_id and owner_id=v_owner;
    v_reclaim := public.claim_workflow_action('at-p5-lease-recovery-worker');
    if v_reclaim is not null then
        raise exception 'AT-P5-019: expired external compensation lease was automatically replayed';
    end if;
    if not exists (
        select 1 from public.workflow_actions
         where id=v_lease_compensation_id and status='failed'
           and failure_code='COMPENSATION_OUTCOME_UNKNOWN'
    ) or not exists (
        select 1 from public.workflow_actions
         where id=v_lease_original_id and status='succeeded'
           and result->'compensation'->>'status'='manual_reconciliation_required'
    ) then
        raise exception 'AT-P5-019: expired external compensation did not preserve original and require manual recovery';
    end if;

    -- External providers are claimable only for the two allowlisted approved action types.
    v_external := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','send_email','email',
        jsonb_build_object(
            'to','recipient@example.test',
            'subject','Approved follow-up',
            'body','Synthetic acceptance only'
        ),
        v_evidence,null,null,null,'at-p5-gmail-action-0001',repeat('a',64)
    );
    v_email_action_id := (v_external->'action'->>'id')::uuid;
    perform public.decide_workflow_approval(
        v_owner,(v_external->'approval'->>'id')::uuid,'approved','AT-P5 Gmail approved'
    );
    v_claim := public.claim_workflow_action('at-p5-gmail-worker');
    if v_claim is null
       or (v_claim->'action'->>'id')::uuid <> v_email_action_id
       or v_claim->'action'->>'destination' <> 'email' then
        raise exception 'AT-P5-016: approved Gmail send action was not claimable';
    end if;
    perform public.complete_workflow_action(
        v_email_action_id,'at-p5-gmail-worker',
        jsonb_build_object('provider','gmail','message_id','synthetic-message','sent',true)
    );

    v_external := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','create_calendar_event','calendar',
        jsonb_build_object(
            'summary','Approved project review',
            'start','2026-12-08T10:00:00+05:30',
            'end','2026-12-08T10:30:00+05:30',
            'timezone','Asia/Kolkata'
        ),
        v_evidence,null,null,null,'at-p5-calendar-action-0001',repeat('b',64)
    );
    v_calendar_action_id := (v_external->'action'->>'id')::uuid;
    perform public.decide_workflow_approval(
        v_owner,(v_external->'approval'->>'id')::uuid,'approved','AT-P5 Calendar approved'
    );
    v_claim := public.claim_workflow_action('at-p5-calendar-worker');
    if v_claim is null
       or (v_claim->'action'->>'id')::uuid <> v_calendar_action_id
       or v_claim->'action'->>'destination' <> 'calendar' then
        raise exception 'AT-P5-016: approved Calendar event action was not claimable';
    end if;
    perform public.complete_workflow_action(
        v_calendar_action_id,'at-p5-calendar-worker',
        jsonb_build_object('provider','google_calendar','event_id','synthetic-event','created',true)
    );

    v_external := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','send_email','email',
        jsonb_build_object(
            'to','recipient@example.test',
            'subject','Ambiguous external action',
            'body','Synthetic lease recovery acceptance only'
        ),
        v_evidence,null,null,null,'at-p5-gmail-ambiguous-0001',repeat('c',64)
    );
    v_ambiguous_action_id := (v_external->'action'->>'id')::uuid;
    perform public.decide_workflow_approval(
        v_owner,(v_external->'approval'->>'id')::uuid,'approved','AT-P5 ambiguous Gmail approved'
    );
    v_claim := public.claim_workflow_action('at-p5-gmail-crash-worker');
    if v_claim is null
       or (v_claim->'action'->>'id')::uuid <> v_ambiguous_action_id then
        raise exception 'AT-P5-017: approved Gmail action was not claimed for lease-expiry test';
    end if;
    update public.workflow_actions
       set lease_until=now()-interval '1 minute'
     where id=v_ambiguous_action_id;
    v_claim := public.claim_workflow_action('at-p5-recovery-worker');
    if v_claim is not null then
        raise exception 'AT-P5-017: expired external action was automatically replayed';
    end if;
    if not exists (
        select 1 from public.workflow_actions
         where id=v_ambiguous_action_id
           and status='failed'
           and failure_code='EXTERNAL_ACTION_OUTCOME_UNKNOWN'
    ) or not exists (
        select 1 from public.workflow_audit_events
         where action_id=v_ambiguous_action_id
           and event_type='action.external_outcome_unknown'
    ) then
        raise exception 'AT-P5-017: ambiguous external action lacks a terminal audit record';
    end if;

    v_action_id := v_external_original_id;
    perform set_config('app.test_workflow_action_id',v_action_id::text,true);

    v_rejected := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','prepare_follow_up_draft','internal',
        v_payload,v_evidence,null,null,null,'at-p5-rejected-0001',repeat('d',64)
    );
    v_rejected := public.decide_workflow_approval(
        v_owner,(v_rejected->'approval'->>'id')::uuid,'rejected','AT-P5 rejected'
    );
    if v_rejected->'approval'->>'status' <> 'rejected'
       or v_rejected->'action'->>'status' <> 'rejected'
       or v_rejected->'run'->>'status' <> 'cancelled' then
        raise exception 'AT-P5-008: rejected approval did not cancel its action/run';
    end if;

    v_expired := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','prepare_follow_up_draft','internal',
        v_payload,v_evidence,null,null,null,'at-p5-expired-0001',repeat('e',64)
    );
    update public.workflow_approvals
       set expires_at = now() - interval '1 minute'
     where id = (v_expired->'approval'->>'id')::uuid;
    v_expired := public.decide_workflow_approval(
        v_owner,(v_expired->'approval'->>'id')::uuid,'approved','late approval attempt'
    );
    if v_expired->'approval'->>'status' <> 'expired'
       or v_expired->'action'->>'status' <> 'cancelled'
       or v_expired->'run'->>'status' <> 'cancelled' then
        raise exception 'AT-P5-009: expired approval was not rejected and cancelled';
    end if;

    v_pending := public.create_workflow_action(
        v_owner,'meeting_follow_up','user','prepare_follow_up_draft','internal',
        v_payload,v_evidence,null,null,null,'at-p5-pending-0001',repeat('f',64)
    );
    v_claim := public.claim_workflow_action('at-p5-worker-c');
    if v_claim is not null then
        raise exception 'AT-P5-010: pending/rejected/expired action was claimable';
    end if;

    -- Deleting a meeting must detach/cancel active workflow state without cascading audit history.
    insert into public.meetings (id, owner_id, source)
    values (v_meeting_id, v_owner, 'web');
    v_deleted_workflow := public.create_workflow_action(
        v_owner,'meeting_follow_up','meeting','prepare_follow_up_draft','internal',
        v_payload,v_evidence,v_meeting_id,null,null,'at-p5-meeting-delete-0001',repeat('9',64)
    );
    v_delete_run_id := (v_deleted_workflow->'run'->>'id')::uuid;
    v_delete_action_id := (v_deleted_workflow->'action'->>'id')::uuid;
    v_delete_approval_id := (v_deleted_workflow->'approval'->>'id')::uuid;
    select count(*) into v_delete_audit_count
      from public.workflow_audit_events where workflow_run_id = v_delete_run_id;

    delete from public.meetings where id = v_meeting_id and owner_id = v_owner;

    if exists (select 1 from public.workflow_runs where id = v_delete_run_id) is not true
       or exists (
           select 1 from public.workflow_runs
            where id = v_delete_run_id and source_meeting_id is null
              and status = 'cancelled'
       ) is not true then
        raise exception 'AT-P5-014: meeting deletion did not preserve and detach the workflow run';
    end if;
    if exists (
        select 1 from public.workflow_actions
         where id = v_delete_action_id and status = 'cancelled'
           and failure_code = 'SOURCE_MEETING_DELETED'
    ) is not true then
        raise exception 'AT-P5-014: meeting deletion did not cancel the outstanding action';
    end if;
    if exists (
        select 1 from public.workflow_approvals
         where id = v_delete_approval_id and status = 'revoked'
    ) is not true then
        raise exception 'AT-P5-014: meeting deletion did not revoke its pending approval';
    end if;
    if (select count(*) from public.workflow_audit_events where workflow_run_id = v_delete_run_id)
       <> v_delete_audit_count then
        raise exception 'AT-P5-014: meeting deletion removed workflow audit history';
    end if;

    if has_table_privilege('service_role','public.workflow_audit_events','UPDATE')
       or has_table_privilege('service_role','public.workflow_audit_events','DELETE') then
        raise exception 'AT-P5-011: workflow audit events are mutable by service_role';
    end if;

    foreach v_table in array array[
        'workflow_runs','workflow_actions','workflow_approvals',
        'workflow_action_attempts','workflow_audit_events',
        'integration_connections','webhook_subscriptions','webhook_deliveries'
    ] loop
        select c.relrowsecurity into v_rls_enabled
          from pg_class c join pg_namespace n on n.oid = c.relnamespace
         where n.nspname = 'public' and c.relname = v_table;
        if coalesce(v_rls_enabled,false) is not true then
            raise exception 'AT-P5-012: RLS is not enabled for public.%',v_table;
        end if;
        if not exists (
            select 1 from pg_policies
             where schemaname = 'public' and tablename = v_table
               and coalesce(qual,'') ilike '%auth.uid%'
        ) then
            raise exception 'AT-P5-012: owner-scoped SELECT policy is missing for public.%',v_table;
        end if;
    end loop;
end
$acceptance$;

set local role authenticated;
select set_config('request.jwt.claim.sub', current_setting('app.test_other_owner_id'), true);
select set_config(
    'request.jwt.claims',
    jsonb_build_object(
        'sub', current_setting('app.test_other_owner_id'),
        'role', 'authenticated'
    )::text,
    true
);
do $rls_other$
begin
    if auth.uid() is distinct from current_setting('app.test_other_owner_id')::uuid then
        raise exception 'AT-P5-013A: authenticated JWT did not resolve the other-owner identity';
    end if;
    if exists (
        select 1 from public.workflow_actions
        where id = current_setting('app.test_workflow_action_id')::uuid
    ) then
        raise exception 'AT-P5-013: another owner can read a workflow action';
    end if;
end
$rls_other$;

select set_config('request.jwt.claim.sub', current_setting('app.test_owner_id'), true);
do $rls_owner$
begin
    if not exists (
        select 1 from public.workflow_actions
        where id = current_setting('app.test_workflow_action_id')::uuid
    ) then
        raise exception 'AT-P5-013: owner cannot read their own workflow action';
    end if;
end
$rls_owner$;
reset role;

rollback;
