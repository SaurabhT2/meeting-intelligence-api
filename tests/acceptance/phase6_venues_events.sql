\set ON_ERROR_STOP on

-- Phase 6 completion (P6-03 venues, P6-08 events): constraints, two-user RLS, least privilege and cascades.
-- The whole fixture is rolled back; use only the synthetic auth.users seeded by CI.

begin;
select set_config('app.test_owner_id', :'owner_id', true);
select set_config('app.test_other_owner_id', :'other_owner_id', true);

do $setup$
declare
  v_owner uuid := current_setting('app.test_owner_id')::uuid;
  v_other uuid := current_setting('app.test_other_owner_id')::uuid;
  v_mine uuid;
  v_theirs uuid;
begin
  if v_owner = v_other then
    raise exception 'AT-P6-V00: owner and other-owner fixtures must be distinct';
  end if;
  insert into public.meetings(owner_id, title, source) values(v_owner, 'AT-P6 venue fixture', 'android')
    returning id into v_mine;
  insert into public.meetings(owner_id, title, source) values(v_other, 'AT-P6 other fixture', 'android')
    returning id into v_theirs;
  perform set_config('app.test_meeting_id', v_mine::text, true);
  perform set_config('app.test_other_meeting_id', v_theirs::text, true);
end
$setup$;

-- ---------------------------------------------------------------- service role (the API)
set local role service_role;

do $venues$
declare
  v_owner uuid := current_setting('app.test_owner_id')::uuid;
begin
  insert into public.meeting_location_venues(owner_id, name, latitude, longitude, radius_meters)
  values(v_owner, 'Pune HQ', 18.520, 73.857, 250);

  begin
    insert into public.meeting_location_venues(owner_id, name, latitude, longitude)
    values(v_owner, 'Exact coordinates', 18.5204321, 73.8567891);
    raise exception 'AT-P6-V01: unrounded (exact) venue coordinates were accepted';
  exception when check_violation then null;
  end;

  begin
    insert into public.meeting_location_venues(owner_id, name, latitude, longitude)
    values(v_owner, '  pune hq ', 18.520, 73.857);
    raise exception 'AT-P6-V02: duplicate venue name (case/space-insensitive) was accepted';
  exception when unique_violation then null;
  end;

  begin
    insert into public.meeting_location_venues(owner_id, name, latitude, longitude, radius_meters)
    values(v_owner, 'Tiny radius', 18.520, 73.857, 10);
    raise exception 'AT-P6-V03: out-of-range venue radius was accepted';
  exception when check_violation then null;
  end;

  begin
    insert into public.meeting_location_venues(owner_id, name, latitude, longitude)
    values(v_owner, '   ', 18.520, 73.857);
    raise exception 'AT-P6-V04: blank venue name was accepted';
  exception when check_violation then null;
  end;

  -- The same name is fine for a different user.
  insert into public.meeting_location_venues(owner_id, name, latitude, longitude)
  values(current_setting('app.test_other_owner_id')::uuid, 'Pune HQ', 18.520, 73.857);
end
$venues$;

do $events$
declare
  v_owner uuid := current_setting('app.test_owner_id')::uuid;
  v_other uuid := current_setting('app.test_other_owner_id')::uuid;
  v_mine uuid := current_setting('app.test_meeting_id')::uuid;
  v_theirs uuid := current_setting('app.test_other_meeting_id')::uuid;
  v_event uuid;
  v_event2 uuid;
begin
  insert into public.meeting_location_events(owner_id, name, kind, starts_on, ends_on, timezone)
  values(v_owner, 'PyCon', 'conference', '2026-12-01', '2026-12-03', 'Asia/Kolkata')
  returning id into v_event;
  insert into public.meeting_location_events(owner_id, name, kind, starts_on, ends_on)
  values(v_owner, 'Team offsite', 'offsite', '2026-12-10', '2026-12-11')
  returning id into v_event2;

  begin
    insert into public.meeting_location_events(owner_id, name, kind, starts_on, ends_on)
    values(v_owner, 'Bad kind', 'party', '2026-12-01', '2026-12-02');
    raise exception 'AT-P6-V05: unknown event kind was accepted';
  exception when check_violation then null;
  end;

  begin
    insert into public.meeting_location_events(owner_id, name, kind, starts_on, ends_on)
    values(v_owner, 'Backwards', 'conference', '2026-12-05', '2026-12-01');
    raise exception 'AT-P6-V06: event ending before it starts was accepted';
  exception when check_violation then null;
  end;

  begin
    insert into public.meeting_location_events(owner_id, name, kind, starts_on, ends_on)
    values(v_owner, 'Too long', 'offsite', '2026-12-01', '2027-02-01');
    raise exception 'AT-P6-V07: event longer than 31 days was accepted';
  exception when check_violation then null;
  end;

  -- Membership: own meeting into own event works.
  insert into public.meeting_location_event_meetings(event_id, meeting_id, owner_id)
  values(v_event, v_mine, v_owner);

  -- A meeting belongs to at most one event.
  begin
    insert into public.meeting_location_event_meetings(event_id, meeting_id, owner_id)
    values(v_event2, v_mine, v_owner);
    raise exception 'AT-P6-V08: one meeting was attached to two events';
  exception when unique_violation then null;
  end;

  -- An event can never contain another user's meeting (composite owner foreign keys).
  begin
    insert into public.meeting_location_event_meetings(event_id, meeting_id, owner_id)
    values(v_event, v_theirs, v_owner);
    raise exception 'AT-P6-V09: another user''s meeting was attached to my event';
  exception when foreign_key_violation then null;
  end;

  -- Deleting an event removes membership but never the meeting.
  delete from public.meeting_location_events where id = v_event;
  if exists (select 1 from public.meeting_location_event_meetings where event_id = v_event) then
    raise exception 'AT-P6-V10: event deletion left membership rows behind';
  end if;
  if not exists (select 1 from public.meetings where id = v_mine) then
    raise exception 'AT-P6-V11: event deletion removed the meeting';
  end if;

  -- Deleting a meeting removes its membership but not the event.
  insert into public.meeting_location_event_meetings(event_id, meeting_id, owner_id)
  values(v_event2, v_mine, v_owner);
  delete from public.meetings where id = v_mine;
  if exists (select 1 from public.meeting_location_event_meetings where meeting_id = v_mine) then
    raise exception 'AT-P6-V12: meeting deletion left membership rows behind';
  end if;
  if not exists (select 1 from public.meeting_location_events where id = v_event2) then
    raise exception 'AT-P6-V13: meeting deletion removed the event';
  end if;
end
$events$;

reset role;

-- ---------------------------------------------------------------- authenticated owner: read-only, own rows
set local role authenticated;
select set_config('request.jwt.claim.sub', current_setting('app.test_owner_id'), true);
select set_config(
  'request.jwt.claims',
  jsonb_build_object('sub', current_setting('app.test_owner_id'), 'role', 'authenticated')::text,
  true
);

do $rls$
begin
  if (select count(*) from public.meeting_location_venues) <> 1
     or exists (select 1 from public.meeting_location_venues
                where owner_id = current_setting('app.test_other_owner_id')::uuid) then
    raise exception 'AT-P6-V14: venue RLS did not isolate the owner';
  end if;
  if exists (select 1 from public.meeting_location_events
             where owner_id = current_setting('app.test_other_owner_id')::uuid) then
    raise exception 'AT-P6-V15: event RLS exposed another user''s event';
  end if;

  begin
    insert into public.meeting_location_venues(owner_id, name, latitude, longitude)
    values(current_setting('app.test_owner_id')::uuid, 'Direct write', 18.520, 73.857);
    raise exception 'AT-P6-V16: authenticated user wrote a venue directly, bypassing the API';
  exception when insufficient_privilege then null;
  end;

  begin
    insert into public.meeting_location_events(owner_id, name, kind, starts_on, ends_on)
    values(current_setting('app.test_owner_id')::uuid, 'Direct', 'offsite', '2026-12-01', '2026-12-02');
    raise exception 'AT-P6-V17: authenticated user wrote an event directly, bypassing the API';
  exception when insufficient_privilege then null;
  end;

  begin
    update public.meeting_location_venues set name = 'Renamed';
    raise exception 'AT-P6-V18: authenticated user updated a venue directly';
  exception when insufficient_privilege then null;
  end;

  begin
    delete from public.meeting_location_venues;
    raise exception 'AT-P6-V19: authenticated user deleted venues directly';
  exception when insufficient_privilege then null;
  end;
end
$rls$;

reset role;
rollback;
