\set ON_ERROR_STOP on
-- Transactional acceptance for authenticated, owner-bound and replay-safe Google push events.
begin;
select set_config('app.gwe_owner', :'owner_id', true);

do $fixture$
declare
  v_owner uuid := current_setting('app.gwe_owner')::uuid;
  v_connection uuid;
begin
  insert into public.meeting_capture_connections(
    owner_id, provider, external_account_id, status, granted_scopes
  ) values (
    v_owner, 'google_meet', 'events-acceptance@example.invalid', 'connected',
    array['meetings.space.readonly']::text[]
  ) returning id into v_connection;

  insert into public.meeting_capture_event_subscriptions(
    owner_id, connection_id, provider_subscription_name, provider_resource_name,
    event_types, status, expires_at
  ) values (
    v_owner, v_connection,
    'projects/mi-acceptance/subscriptions/meet-events',
    '//meet.googleapis.com/spaces/space-acceptance',
    array[
      'google.workspace.meet.conference.v2.started',
      'google.workspace.meet.transcript.v2.fileGenerated'
    ]::text[],
    'active', now() + interval '1 day'
  );
end
$fixture$;

set local role service_role;
do $accept$
declare
  v_owner uuid := current_setting('app.gwe_owner')::uuid;
  v_owner_result uuid;
  v_delivery uuid;
  v_delivery_replay uuid;
  v_duplicate boolean;
  v_duplicate_replay boolean;
  v_count integer;
  v_denied boolean := false;
begin
  select owner_id, delivery_id, duplicate
    into v_owner_result, v_delivery, v_duplicate
    from public.accept_google_workspace_event(
      'projects/mi-acceptance/subscriptions/meet-events',
      'cloud-event-1',
      'google.workspace.meet.transcript.v2.fileGenerated',
      '//meet.googleapis.com/spaces/space-acceptance/conferenceRecords/conf-1',
      '{"transcript":{"name":"conferenceRecords/conf-1/transcripts/t-1"}}'::jsonb,
      'pubsub-message-1'
    );
  if v_owner_result <> v_owner or v_delivery is null or v_duplicate then
    raise exception 'AT-GWE-001: first event delivery was not accepted for the subscription owner';
  end if;

  select owner_id, delivery_id, duplicate
    into v_owner_result, v_delivery_replay, v_duplicate_replay
    from public.accept_google_workspace_event(
      'projects/mi-acceptance/subscriptions/meet-events',
      'cloud-event-1',
      'google.workspace.meet.transcript.v2.fileGenerated',
      '//meet.googleapis.com/spaces/space-acceptance/conferenceRecords/conf-1',
      '{"transcript":{"name":"conferenceRecords/conf-1/transcripts/t-1"}}'::jsonb,
      'pubsub-message-retry'
    );
  if v_delivery_replay <> v_delivery or not v_duplicate_replay then
    raise exception 'AT-GWE-002: duplicate event created a second delivery';
  end if;

  select count(*) into v_count
    from public.meeting_capture_event_deliveries
   where subscription_id = (
     select id from public.meeting_capture_event_subscriptions
      where provider_subscription_name = 'projects/mi-acceptance/subscriptions/meet-events'
   );
  if v_count <> 1 then
    raise exception 'AT-GWE-003: expected exactly one event delivery row';
  end if;

  begin
    perform * from public.accept_google_workspace_event(
      'projects/mi-acceptance/subscriptions/meet-events',
      'cloud-event-2',
      'google.workspace.meet.transcript.v2.fileGenerated',
      '//meet.googleapis.com/spaces/another-space/conferenceRecords/conf-2',
      '{"transcript":{"name":"transcript-2"}}'::jsonb,
      'pubsub-message-2'
    );
  exception when no_data_found then
    v_denied := true;
  end;
  if not v_denied then
    raise exception 'AT-GWE-004: event for an unrelated Meet space was accepted';
  end if;
end
$accept$;

reset role;
rollback;
