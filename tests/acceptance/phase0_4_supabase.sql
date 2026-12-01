-- Meeting Intelligence Phase 0-4 database acceptance suite.
-- Execute against the dedicated non-production Whisper project.
-- All fixture writes are enclosed in a transaction and rolled back.
begin;

select set_config('app.test_owner_id', :'owner_id', true);
select set_config('app.test_other_owner_id', :'other_owner_id', true);

do $acceptance$
declare
  v_owner uuid;
  v_other uuid;
  v_meeting_1 uuid := gen_random_uuid();
  v_meeting_2 uuid := gen_random_uuid();
  v_entity uuid;
  v_old_decision uuid;
  v_new_decision uuid;
  v_commitment_id uuid;
  v_carried_id uuid;
  v_job_id uuid;
  v_first jsonb;
  v_duplicate jsonb;
  v_carried jsonb;
  v_closed jsonb;
  v_decision jsonb;
  v_revision jsonb;
  v_superseded jsonb;
  v_job record;
  v_due date := date '2026-12-15';
  v_source_key text := repeat('b',64);
  v_count integer;
  v_rls_enabled boolean;
  v_table text;
  v_required_tables text[] := array[
    'meetings','transcripts','meeting_artifacts','transcription_jobs',
    'meeting_marks','meeting_folders','meeting_tags','meeting_human_notes',
    'meeting_assistant_answers','meeting_assistant_jobs',
    'action_items','action_item_events','memory_entities','memory_entity_aliases',
    'memory_entity_relationships','memory_observations','interaction_timeline',
    'interaction_timeline_entities','memory_decisions','memory_decision_revisions',
    'memory_decision_links','memory_ingestion_runs'
  ];
  v_rls_tables text[] := array[
    'meetings','transcripts','meeting_artifacts','meeting_marks','meeting_folders',
    'meeting_tags','meeting_human_notes','meeting_assistant_answers','action_items',
    'action_item_events','memory_entities','memory_entity_aliases',
    'memory_entity_relationships','memory_observations','interaction_timeline',
    'interaction_timeline_entities','memory_decisions','memory_decision_revisions',
    'memory_decision_links','memory_ingestion_runs'
  ];
begin
  -- Use the exact synthetic identities supplied to the SQL runner. Selecting
  -- "latest" users is nondeterministic when seed timestamps tie and can make the
  -- inserted owner differ from request.jwt.claim.sub in the RLS assertions below.
  v_owner := current_setting('app.test_owner_id')::uuid;
  v_other := current_setting('app.test_other_owner_id')::uuid;
  if v_owner = v_other
     or not exists (select 1 from auth.users where id = v_owner)
     or not exists (select 1 from auth.users where id = v_other) then
    raise exception 'AT-P0-001: two distinct configured test identities are required in auth.users';
  end if;

  -- P0: schema, RLS and ownership policy readiness.
  foreach v_table in array v_required_tables loop
    if to_regclass('public.' || v_table) is null then
      raise exception 'AT-P0-002: required table missing: %', v_table;
    end if;
  end loop;
  foreach v_table in array v_rls_tables loop
    select c.relrowsecurity into v_rls_enabled
      from pg_class c join pg_namespace n on n.oid=c.relnamespace
     where n.nspname='public' and c.relname=v_table;
    if not coalesce(v_rls_enabled,false) then
      raise exception 'AT-P0-003: RLS is not enabled on %',v_table;
    end if;
    if not exists (
      select 1 from pg_policies p
       where p.schemaname='public' and p.tablename=v_table
         and p.roles @> array['authenticated']::name[]
         and coalesce(p.qual,'') ilike '%auth.uid%'
    ) and v_table not in ('meeting_assistant_answers') then
      raise exception 'AT-P0-004: owner-scoped authenticated policy missing on %',v_table;
    end if;
  end loop;

  -- P1: persisted meeting/transcript/artifact lifecycle.
  insert into public.meetings(id,owner_id,title,source,started_at,ended_at)
  values
    (v_meeting_1,v_owner,'AT P1 source meeting','android',now()-interval '5 minutes',now()),
    (v_meeting_2,v_owner,'AT P1 follow-up meeting','web',now()-interval '2 minutes',now());
  -- Keep the RLS fixture alive: v_meeting_1 is deliberately deleted by the P4 cascade check.
  perform set_config('app.test_meeting_id', v_meeting_2::text, true);
  insert into public.transcripts(meeting_id,owner_id,content,source,is_final,language)
  values(v_meeting_1,v_owner,
    'We agreed to deliver the revised proposal by 15 December. Alex owns the action.',
    'manual_import',true,'en');
  insert into public.meeting_artifacts(meeting_id,owner_id,artifact_type,content,generated_by)
  values(v_meeting_1,v_owner,'summary',
    '{"summary":"Proposal delivery agreed","action_items":[{"text":"Deliver revised proposal","owner":"Alex","due_date":"2026-12-15"}]}'::jsonb,
    'acceptance-suite');
  select count(*) into v_count from public.transcripts
   where meeting_id=v_meeting_1 and owner_id=v_owner and is_final=true;
  if v_count <> 1 then raise exception 'AT-P1-001: transcript persistence failed'; end if;
  select count(*) into v_count from public.meeting_artifacts
   where meeting_id=v_meeting_1 and owner_id=v_owner and artifact_type='summary';
  if v_count <> 1 then raise exception 'AT-P1-002: structured notes persistence failed'; end if;

  -- P2: personal workspace metadata persistence.
  insert into public.meeting_folders(owner_id,name) values(v_owner,'AT Acceptance Folder');
  insert into public.meeting_tags(owner_id,name,color) values(v_owner,'AT Acceptance Tag','#334155');
  insert into public.meeting_marks(owner_id,meeting_id,kind,label,start_seconds)
  values(v_owner,v_meeting_1,'bookmark','Decision point',42.5);
  insert into public.meeting_human_notes(owner_id,meeting_id,body,start_seconds)
  values(v_owner,v_meeting_1,'Confirm proposal delivery date.',48.0);
  select count(*) into v_count from public.meeting_marks
   where owner_id=v_owner and meeting_id=v_meeting_1 and label='Decision point';
  if v_count <> 1 then raise exception 'AT-P2-001: meeting bookmark persistence failed'; end if;
  select count(*) into v_count from public.meeting_human_notes
   where owner_id=v_owner and meeting_id=v_meeting_1;
  if v_count <> 1 then raise exception 'AT-P2-002: human note persistence failed'; end if;

  -- P3: durable assistant queue, worker lease and result persistence.
  select id into v_job_id from public.enqueue_meeting_assistant_job(
    v_owner,array[v_meeting_1]::uuid[],'What was agreed about the proposal?','acceptance-model'
  );
  if v_job_id is null then raise exception 'AT-P3-001: assistant job enqueue failed'; end if;
  select * into v_job from public.claim_meeting_assistant_job(v_owner,'acceptance-worker',120);
  if v_job.id <> v_job_id or v_job.status <> 'processing' or v_job.attempt_count <> 1 then
    raise exception 'AT-P3-002: assistant worker claim/lease failed';
  end if;
  select * into v_job from public.complete_meeting_assistant_job(
    v_job_id,'acceptance-worker',
    jsonb_build_object('answer','Deliver the revised proposal by 15 December.','citations',jsonb_build_array(jsonb_build_object('meeting_id',v_meeting_1,'start_seconds',42.5)),'confidence','high')
  );
  if v_job.status <> 'succeeded' or v_job.result is null then
    raise exception 'AT-P3-003: assistant result was not persisted';
  end if;
  insert into public.meeting_assistant_answers(
    owner_id,title,question,answer,source_meeting_ids,citations,confidence,prompt_version
  ) values (
    v_owner,'AT saved answer','What was agreed about the proposal?',
    'Deliver the revised proposal by 15 December.',array[v_meeting_1]::uuid[],
    jsonb_build_array(jsonb_build_object('meeting_id',v_meeting_1,'start_seconds',42.5)),'high','acceptance-v1'
  );
  select count(*) into v_count from public.meeting_assistant_answers
   where owner_id=v_owner and question='What was agreed about the proposal?';
  if v_count <> 1 then raise exception 'AT-P3-004: cited answer persistence failed'; end if;

  -- P4: Executive Memory entity and decision revision/supersession lifecycle.
  insert into public.memory_entities(owner_id,entity_type,canonical_name,attributes)
  values(v_owner,'project','AT Project North','{"source":"acceptance-suite"}'::jsonb)
  returning id into v_entity;
  v_decision := public.create_memory_decision(
    v_owner,'AT launch date','Launch on 15 December.','accepted',v_entity,
    v_meeting_1,null,42.5,55.0,'Initial approved decision'
  );
  v_old_decision := (v_decision->>'id')::uuid;
  v_decision := public.create_memory_decision(
    v_owner,'AT revised launch date','Launch on 20 December.','accepted',v_entity,
    v_meeting_2,null,10.0,20.0,'Revised approved decision'
  );
  v_new_decision := (v_decision->>'id')::uuid;
  v_revision := public.append_memory_decision_revision(
    v_owner,v_new_decision,1,'AT revised launch date','Launch on 22 December.',
    'accepted','Updated after customer confirmation.',v_meeting_2,null,10.0,20.0,v_entity
  );
  if (v_revision->>'current_revision')::integer <> 2 then
    raise exception 'AT-P4-001: decision revision did not advance';
  end if;
  begin
    perform public.append_memory_decision_revision(
      v_owner,v_new_decision,1,null,'Stale revision update.',null,'Stale write.'
    );
    raise exception 'AT-P4-002: stale decision revision was accepted';
  exception when sqlstate '40001' then
    null;
  end;
  v_superseded := public.supersede_memory_decision(
    v_owner,v_new_decision,v_old_decision,1,'Newer approved decision supersedes old date.'
  );
  if v_superseded->'superseded_decision'->>'status' <> 'superseded' then
    raise exception 'AT-P4-003: prior decision was not marked superseded';
  end if;
  select count(*) into v_count from public.memory_decision_links
   where owner_id=v_owner and newer_decision_id=v_new_decision
     and superseded_decision_id=v_old_decision;
  if v_count <> 1 then raise exception 'AT-P4-004: decision supersession link missing'; end if;

  -- P4: Commitment Ledger ingestion, idempotency, verification, carry-forward,
  -- due-date preservation, closure evidence, ownership and audit trail.
  v_first := public.ingest_action_item_commitment(
    v_owner,v_meeting_1,'Deliver the revised proposal','Alex',v_due,42.5,v_source_key
  );
  if (v_first->>'created')::boolean is not true then
    raise exception 'AT-P4-005: commitment ingestion failed';
  end if;
  v_commitment_id := (v_first->'action_item'->>'id')::uuid;
  v_duplicate := public.ingest_action_item_commitment(
    v_owner,v_meeting_1,'Deliver the revised proposal','Alex',v_due,42.5,v_source_key
  );
  if (v_duplicate->>'created')::boolean is not false
     or (v_duplicate->'action_item'->>'id')::uuid <> v_commitment_id then
    raise exception 'AT-P4-006: duplicate commitment was not idempotent';
  end if;
  perform public.review_action_item_commitment(v_owner,v_commitment_id,'confirmed',v_owner);
  v_carried := public.carry_forward_action_item_commitment(
    v_owner,v_commitment_id,v_meeting_2,null,false,v_owner
  );
  v_carried_id := (v_carried->>'id')::uuid;
  if (v_carried->>'due_date')::date <> v_due
     or (v_carried->>'carried_from')::uuid <> v_commitment_id then
    raise exception 'AT-P4-007: carry-forward did not preserve due date/source';
  end if;
  begin
    perform public.close_action_item_commitment(v_owner,v_carried_id,'   ',v_owner);
    raise exception 'AT-P4-008: blank closure evidence was accepted';
  exception when sqlstate '22023' then
    null;
  end;
  begin
    perform public.close_action_item_commitment(v_other,v_carried_id,'Other user',v_other);
    raise exception 'AT-P4-009: cross-owner closure was accepted';
  exception when no_data_found then
    null;
  end;
  v_closed := public.close_action_item_commitment(
    v_owner,v_carried_id,'Proposal sent; evidence AT-P4-closure-001',v_owner
  );
  if v_closed->>'status' <> 'done'
     or v_closed->>'closure_evidence' <> 'Proposal sent; evidence AT-P4-closure-001'
     or (v_closed->>'closed_by')::uuid <> v_owner
     or v_closed->>'completed_at' is null then
    raise exception 'AT-P4-010: closure evidence/actor/timestamp not persisted';
  end if;
  select count(*) into v_count from public.action_item_events
   where owner_id=v_owner and action_item_id in (v_commitment_id,v_carried_id);
  if v_count < 4 then raise exception 'AT-P4-011: commitment audit history incomplete'; end if;

  -- P4: verify source meeting deletion removes saved Q&A derived from it.
  delete from public.meetings where id=v_meeting_1 and owner_id=v_owner;
  select count(*) into v_count from public.meeting_assistant_answers
   where owner_id=v_owner and v_meeting_1=any(source_meeting_ids);
  if v_count <> 0 then raise exception 'AT-P4-012: saved answer outlived its source meeting'; end if;
end
$acceptance$;

-- Execute the owner policies as authenticated users, not as the database owner.
set local role authenticated;
select set_config('request.jwt.claim.sub', current_setting('app.test_owner_id'), true);
select set_config(
  'request.jwt.claims',
  jsonb_build_object(
    'sub', current_setting('app.test_owner_id'),
    'role', 'authenticated'
  )::text,
  true
);
do $rls_owner$
declare
  v_created_meeting_id uuid;
begin
  if auth.uid() is distinct from current_setting('app.test_owner_id')::uuid then
    raise exception 'AT-P0-012: authenticated JWT did not resolve the configured owner identity';
  end if;
  if not exists (
    select 1 from public.meetings
    where id = current_setting('app.test_meeting_id')::uuid
  ) then
    raise exception 'AT-P0-013: owner cannot read their own meeting under RLS';
  end if;

  insert into public.meetings(owner_id,title,source)
  values(auth.uid(),'AT authenticated owner-created meeting','android')
  returning id into v_created_meeting_id;
  if not exists (
    select 1 from public.meetings where id = v_created_meeting_id
  ) then
    raise exception 'AT-P0-013A: authenticated owner cannot read a meeting they created';
  end if;
end
$rls_owner$;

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
declare
  v_affected integer;
begin
  if auth.uid() is distinct from current_setting('app.test_other_owner_id')::uuid then
    raise exception 'AT-P0-014A: authenticated JWT did not resolve the configured other-owner identity';
  end if;
  if exists (
    select 1 from public.meetings
    where id = current_setting('app.test_meeting_id')::uuid
  ) then
    raise exception 'AT-P0-014: a different authenticated owner can read another user meeting';
  end if;

  update public.meetings
     set title = 'AT unauthorized update'
   where id = current_setting('app.test_meeting_id')::uuid;
  get diagnostics v_affected = row_count;
  if v_affected <> 0 then
    raise exception 'AT-P0-015: another authenticated owner updated a private meeting';
  end if;

  delete from public.meetings
   where id = current_setting('app.test_meeting_id')::uuid;
  get diagnostics v_affected = row_count;
  if v_affected <> 0 then
    raise exception 'AT-P0-016: another authenticated owner deleted a private meeting';
  end if;
end
$rls_other$;
reset role;

set local role anon;
do $rls_anon$
declare
  v_visible boolean := false;
begin
  begin
    select exists (
      select 1 from public.meetings
      where id = current_setting('app.test_meeting_id')::uuid
    ) into v_visible;
  exception when insufficient_privilege then
    v_visible := false;
  end;
  if v_visible then
    raise exception 'AT-P0-017: anonymous client can read a private meeting';
  end if;
end
$rls_anon$;
reset role;

rollback;
