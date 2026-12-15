\set ON_ERROR_STOP on
-- Transactional acceptance: first ingest, replay, owner isolation. Synthetic local users only.
begin;
select set_config('app.mc_owner', :'owner_id', true);
select set_config('app.mc_other', :'other_owner_id', true);

do $fixture$
declare
  v_owner uuid := current_setting('app.mc_owner')::uuid;
  v_connection uuid;
  v_link uuid;
  v_artifact uuid;
begin
  if v_owner = current_setting('app.mc_other')::uuid then
    raise exception 'AT-MC-001: test owners must differ';
  end if;
  insert into public.meeting_capture_connections(
    owner_id, provider, external_account_id, status, granted_scopes
  ) values (
    v_owner, 'google_meet', 'acceptance@example.invalid', 'connected',
    array['meetings.space.readonly']::text[]
  ) returning id into v_connection;

  insert into public.external_meeting_links(
    owner_id, connection_id, provider, external_account_id,
    provider_meeting_id, provider_occurrence_id, canonical_key,
    provider_title, provider_started_at, provider_ended_at
  ) values (
    v_owner, v_connection, 'google_meet', 'acceptance@example.invalid',
    'conferenceRecords/acceptance', '', repeat('a', 64),
    'Meeting Capture acceptance', now() - interval '1 hour', now()
  ) returning id into v_link;

  insert into public.meeting_capture_artifacts(
    owner_id, external_meeting_link_id, provider, artifact_type, provider_artifact_id
  ) values (
    v_owner, v_link, 'google_meet', 'transcript', 'transcripts/acceptance'
  ) returning id into v_artifact;

  perform set_config('app.mc_artifact', v_artifact::text, true);
end
$fixture$;

set local role service_role;
do $ingest$
declare
  v_owner uuid := current_setting('app.mc_owner')::uuid;
  v_other uuid := current_setting('app.mc_other')::uuid;
  v_artifact uuid := current_setting('app.mc_artifact')::uuid;
  v_meeting uuid;
  v_transcript uuid;
  v_replay boolean;
  v_meeting_2 uuid;
  v_transcript_2 uuid;
  v_replay_2 boolean;
  v_count integer;
  v_status text;
  v_saved_transcript uuid;
  v_denied boolean := false;
begin
  select meeting_id, transcript_id, replayed
    into v_meeting, v_transcript, v_replay
    from public.ingest_meeting_capture_transcript(
      v_owner, v_artifact, 'Speaker A: First acceptance transcript.', 'en'
    );
  if v_meeting is null or v_transcript is null or v_replay then
    raise exception 'AT-MC-002: first ingestion failed';
  end if;

  select meeting_id, transcript_id, replayed
    into v_meeting_2, v_transcript_2, v_replay_2
    from public.ingest_meeting_capture_transcript(
      v_owner, v_artifact, 'Speaker A: First acceptance transcript.', 'en'
    );
  if not v_replay_2 or v_meeting_2 <> v_meeting or v_transcript_2 <> v_transcript then
    raise exception 'AT-MC-003: replay created duplicate MI records';
  end if;

  select count(*) into v_count from public.meetings
   where id = v_meeting and owner_id = v_owner;
  if v_count <> 1 then raise exception 'AT-MC-004: expected one meeting'; end if;

  select count(*) into v_count from public.transcripts
   where id = v_transcript and meeting_id = v_meeting and owner_id = v_owner;
  if v_count <> 1 then raise exception 'AT-MC-005: expected one transcript'; end if;

  select status, transcript_id into v_status, v_saved_transcript
    from public.meeting_capture_artifacts
   where id = v_artifact and owner_id = v_owner;
  if v_status <> 'ingested' or v_saved_transcript <> v_transcript then
    raise exception 'AT-MC-006: artifact ledger not finalized';
  end if;

  begin
    perform * from public.ingest_meeting_capture_transcript(
      v_other, v_artifact, 'Cross-owner attempt.', 'en'
    );
  exception when no_data_found then
    v_denied := true;
  end;
  if not v_denied then raise exception 'AT-MC-007: cross-owner ingest was not denied'; end if;
end
$ingest$;

reset role;
rollback;
