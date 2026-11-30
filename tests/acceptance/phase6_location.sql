\set ON_ERROR_STOP on

-- Phase 6 location intelligence: consent gates, two-user RLS and independent deletion.
-- The whole fixture is rolled back; use only the synthetic auth.users seeded by CI.

begin;
select set_config('app.test_owner_id', :'owner_id', true);
select set_config('app.test_other_owner_id', :'other_owner_id', true);

do $phase6_setup$
declare
  v_owner uuid := current_setting('app.test_owner_id')::uuid;
  v_meeting uuid;
begin
  if v_owner = current_setting('app.test_other_owner_id')::uuid then
    raise exception 'AT-P6-001: owner and other-owner fixtures must be distinct';
  end if;

  insert into public.meetings(owner_id, title, source)
  values(v_owner, 'AT-P6 location privacy fixture', 'android')
  returning id into v_meeting;

  -- Global preferences are service-role managed; authenticated clients only read them.
  insert into public.meeting_location_preferences(owner_id, enabled, allow_exact)
  values(v_owner, true, true);

  perform set_config('app.test_meeting_id', v_meeting::text, true);
end
$phase6_setup$;

set local role authenticated;
select set_config('request.jwt.claim.sub', current_setting('app.test_owner_id'), true);
select set_config(
  'request.jwt.claims',
  jsonb_build_object('sub', current_setting('app.test_owner_id'), 'role', 'authenticated')::text,
  true
);

do $phase6_owner$
declare
  v_owner uuid := auth.uid();
  v_meeting uuid := current_setting('app.test_meeting_id')::uuid;
  v_exact_denied boolean := false;
  v_wrong_type_denied boolean := false;
  v_count integer;
  v_approx_snapshot_id uuid;
  v_exact_snapshot_id uuid;
  v_entity_id uuid;
begin
  if v_owner is distinct from current_setting('app.test_owner_id')::uuid then
    raise exception 'AT-P6-002: owner JWT did not resolve to the configured identity';
  end if;

  insert into public.meeting_location_consents(
    owner_id, meeting_id, enabled, allow_exact, consent_version, consented_at
  )
  values(v_owner, v_meeting, true, false, 'phase6-v1', now());

  insert into public.meeting_location_snapshots(
    owner_id, meeting_id, boundary, precision_level, latitude, longitude,
    captured_at, source, consent_version, idempotency_key
  )
  values(
    v_owner, v_meeting, 'start', 'approximate', 18.123, 73.456,
    now(), 'device_location', 'phase6-v1', gen_random_uuid()
  )
  returning id into v_approx_snapshot_id;

  begin
    insert into public.meeting_location_snapshots(
      owner_id, meeting_id, boundary, precision_level, latitude, longitude,
      captured_at, source, consent_version, idempotency_key
    )
    values(
      v_owner, v_meeting, 'end', 'exact', 18.123456, 73.456789,
      now(), 'device_location', 'phase6-v1', gen_random_uuid()
    );
  exception when insufficient_privilege then
    v_exact_denied := true;
  end;

  if not v_exact_denied then
    raise exception 'AT-P6-003: exact coordinates were accepted without both exact-consent switches';
  end if;

  update public.meeting_location_consents
     set allow_exact = true
   where owner_id = v_owner and meeting_id = v_meeting;

  insert into public.meeting_location_snapshots(
    owner_id, meeting_id, boundary, precision_level, latitude, longitude,
    captured_at, source, consent_version, idempotency_key
  )
  values(
    v_owner, v_meeting, 'end', 'exact', 18.123456, 73.456789,
    now(), 'device_location', 'phase6-v1', gen_random_uuid()
  )
  returning id into v_exact_snapshot_id;

  insert into public.memory_entities(owner_id, entity_type, canonical_name)
  values(v_owner, 'account', 'AT-P6 location account')
  returning id into v_entity_id;

  insert into public.meeting_location_entity_links(owner_id, snapshot_id, entity_id, association_type)
  values(v_owner, v_approx_snapshot_id, v_entity_id, 'account');

  begin
    insert into public.meeting_location_entity_links(owner_id, snapshot_id, entity_id, association_type)
    values(v_owner, v_exact_snapshot_id, v_entity_id, 'project');
  exception when insufficient_privilege then
    v_wrong_type_denied := true;
  end;
  if not v_wrong_type_denied then
    raise exception 'AT-P6-014: a location snapshot was linked to an entity with a mismatched type';
  end if;

  if exists (select 1 from public.memory_decisions where source_meeting_id = v_meeting) then
    raise exception 'AT-P6-018: location association created a decision without user action';
  end if;
  if exists (select 1 from public.action_items where meeting_id = v_meeting)
     or exists (select 1 from public.action_item_commitments where meeting_id = v_meeting) then
    raise exception 'AT-P6-019: location association created a commitment without user action';
  end if;
  if exists (
    select 1
      from public.workflow_actions a
      join public.workflow_runs r
        on r.id = a.workflow_run_id and r.owner_id = a.owner_id
     where r.source_meeting_id = v_meeting
  ) then
    raise exception 'AT-P6-020: location association created an external workflow action without user action';
  end if;

  select count(*) into v_count
    from public.meeting_location_snapshots
   where owner_id = v_owner and meeting_id = v_meeting;
  if v_count <> 2 then
    raise exception 'AT-P6-004: owner cannot read both consented location snapshots';
  end if;

  delete from public.meeting_location_snapshots
   where id = v_approx_snapshot_id and owner_id = v_owner;
  get diagnostics v_count = row_count;
  if v_count <> 1 then
    raise exception 'AT-P6-015: owner cannot delete one location snapshot';
  end if;
  if exists (
    select 1 from public.meeting_location_entity_links where snapshot_id = v_approx_snapshot_id
  ) then
    raise exception 'AT-P6-016: deleting one location snapshot did not remove its derived entity link';
  end if;
  if not exists (
    select 1 from public.meeting_location_snapshots where id = v_exact_snapshot_id
  ) then
    raise exception 'AT-P6-017: deleting one snapshot removed an unrelated location snapshot';
  end if;

end
$phase6_owner$;

select set_config('request.jwt.claim.sub', current_setting('app.test_other_owner_id'), true);
select set_config(
  'request.jwt.claims',
  jsonb_build_object('sub', current_setting('app.test_other_owner_id'), 'role', 'authenticated')::text,
  true
);

do $phase6_other$
declare
  v_meeting uuid := current_setting('app.test_meeting_id')::uuid;
  v_count integer;
  v_affected integer;
begin
  if auth.uid() is distinct from current_setting('app.test_other_owner_id')::uuid then
    raise exception 'AT-P6-005: other-owner JWT did not resolve to the configured identity';
  end if;

  select count(*) into v_count
    from public.meeting_location_snapshots
   where meeting_id = v_meeting;
  if v_count <> 0 then
    raise exception 'AT-P6-006: another owner can read private location snapshots';
  end if;

  select count(*) into v_count
    from public.meeting_location_consent_events
   where meeting_id = v_meeting;
  if v_count <> 0 then
    raise exception 'AT-P6-007: another owner can read private location consent events';
  end if;

  update public.meeting_location_snapshots
     set venue_label = 'unauthorized update'
   where meeting_id = v_meeting;
  get diagnostics v_affected = row_count;
  if v_affected <> 0 then
    raise exception 'AT-P6-008: another owner updated private location data';
  end if;

  delete from public.meeting_location_snapshots where meeting_id = v_meeting;
  get diagnostics v_affected = row_count;
  if v_affected <> 0 then
    raise exception 'AT-P6-009: another owner deleted private location data';
  end if;
end
$phase6_other$;

reset role;
set local role anon;
do $phase6_anon$
declare
  v_visible boolean := false;
  v_meeting uuid := current_setting('app.test_meeting_id')::uuid;
begin
  begin
    select exists (
      select 1 from public.meeting_location_snapshots where meeting_id = v_meeting
    ) into v_visible;
  exception when insufficient_privilege then
    v_visible := false;
  end;
  if v_visible then
    raise exception 'AT-P6-010: anonymous role can read private location snapshots';
  end if;
end
$phase6_anon$;

reset role;
-- Consent events are service-role written, like the repository endpoint.
insert into public.meeting_location_consent_events(
  owner_id, meeting_id, scope, enabled, allow_exact, consent_version
)
values(
  current_setting('app.test_owner_id')::uuid,
  current_setting('app.test_meeting_id')::uuid,
  'meeting',
  true,
  true,
  'phase6-v1'
);
-- Simulate the service-role delete endpoint: location history is removed independently
-- and the source meeting remains available.
delete from public.meeting_location_entity_links
 where owner_id = current_setting('app.test_owner_id')::uuid;
delete from public.meeting_location_snapshots
 where owner_id = current_setting('app.test_owner_id')::uuid
   and meeting_id = current_setting('app.test_meeting_id')::uuid;
delete from public.meeting_location_consents
 where owner_id = current_setting('app.test_owner_id')::uuid
   and meeting_id = current_setting('app.test_meeting_id')::uuid;
delete from public.meeting_location_consent_events
 where owner_id = current_setting('app.test_owner_id')::uuid
   and meeting_id = current_setting('app.test_meeting_id')::uuid;
delete from public.meeting_location_preferences
 where owner_id = current_setting('app.test_owner_id')::uuid;

do $phase6_delete$
declare
  v_owner uuid := current_setting('app.test_owner_id')::uuid;
  v_meeting uuid := current_setting('app.test_meeting_id')::uuid;
begin
  if not exists (select 1 from public.meetings where id = v_meeting and owner_id = v_owner) then
    raise exception 'AT-P6-011: deleting location history also deleted its source meeting';
  end if;
  if exists (select 1 from public.meeting_location_snapshots where meeting_id = v_meeting) then
    raise exception 'AT-P6-012: location snapshots remain after independent history deletion';
  end if;
  if exists (select 1 from public.meeting_location_consents where meeting_id = v_meeting) then
    raise exception 'AT-P6-013: meeting consent remains after independent history deletion';
  end if;
end
$phase6_delete$;

rollback;
