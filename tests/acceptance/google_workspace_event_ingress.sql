\set ON_ERROR_STOP on
-- Transactional acceptance for authenticated, owner-bound and replay-safe Google push events.
begin;
select set_config('app.gwe_owner', :'owner_id', true);

do $fixture$
declare
  v_owner uuid := current_setting('app.gwe_owner')::uuid;
  v_connection uuid;
  v_pubsub_endpoint uuid;
begin
  insert into public.meeting_capture_connections(
    owner_id, provider, external_account_id, status, granted_scopes
  ) values (
    v_owner, 'google_meet', 'events-acceptance@example.invalid', 'connected',
    array['meetings.space.readonly']::text[]
  ) returning id into v_connection;

  insert into public.meeting_capture_pubsub_endpoints(
    owner_id, pubsub_topic_name, pubsub_subscription_name, status
  ) values (
    v_owner,
    'projects/mi-acceptance/topics/owner-events',
    'projects/mi-acceptance/subscriptions/owner-events-push',
    'active'
  ) returning id into v_pubsub_endpoint;

  insert into public.meeting_capture_event_subscriptions(
    owner_id, connection_id, pubsub_endpoint_id, workspace_subscription_name,
    provider_resource_name, event_types, status, expires_at
  ) values (
    v_owner, v_connection, v_pubsub_endpoint,
    'subscriptions/workspace-event-1',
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
  v_claimed boolean;
  v_claim_status text;
  v_claim_owner uuid;
  v_claim_connection uuid;
  v_claim_account text;
  v_claim_resource text;
  v_claim_type text;
  v_claim_subject text;
  v_claim_data jsonb;
  v_count integer;
  v_denied boolean := false;
begin
  select owner_id, delivery_id, duplicate
    into v_owner_result, v_delivery, v_duplicate
    from public.accept_google_workspace_event(
      'projects/mi-acceptance/subscriptions/owner-events-push',
      'cloud-event-1',
      'google.workspace.meet.transcript.v2.fileGenerated',
      '//meet.googleapis.com/spaces/space-acceptance/conferenceRecords/conf-1',
      '{"transcript":{"name":"conferenceRecords/conf-1/transcripts/t-1"}}'::jsonb,
      'pubsub-message-1'
    );
  if v_owner_result <> v_owner or v_delivery is null or v_duplicate then
    raise exception 'AT-GWE-001: first event delivery was not accepted for the subscription owner';
  end if;

  select claimed, delivery_status, owner_id, connection_id, external_account_id,
         provider_resource_name, event_type, event_subject, event_data
    into v_claimed, v_claim_status, v_claim_owner, v_claim_connection, v_claim_account,
         v_claim_resource, v_claim_type, v_claim_subject, v_claim_data
    from public.claim_google_workspace_event_delivery(v_delivery);
  if not v_claimed or v_claim_status <> 'processing' or v_claim_owner <> v_owner
     or v_claim_connection is null or v_claim_account <> 'events-acceptance@example.invalid'
     or v_claim_resource <> '//meet.googleapis.com/spaces/space-acceptance'
     or v_claim_type <> 'google.workspace.meet.transcript.v2.fileGenerated'
     or v_claim_data->'transcript'->>'name' is null then
    raise exception 'AT-GWE-005: event claim did not resolve its owner and connection context';
  end if;
  if not public.complete_google_workspace_event_delivery(v_delivery, true, null) then
    raise exception 'AT-GWE-006: event delivery could not be completed';
  end if;

  select owner_id, delivery_id, duplicate
    into v_owner_result, v_delivery_replay, v_duplicate_replay
    from public.accept_google_workspace_event(
      'projects/mi-acceptance/subscriptions/owner-events-push',
      'cloud-event-1',
      'google.workspace.meet.transcript.v2.fileGenerated',
      '//meet.googleapis.com/spaces/space-acceptance/conferenceRecords/conf-1',
      '{"transcript":{"name":"conferenceRecords/conf-1/transcripts/t-1"}}'::jsonb,
      'pubsub-message-retry'
    );
  if v_delivery_replay <> v_delivery or not v_duplicate_replay then
    raise exception 'AT-GWE-002: duplicate event created a second delivery';
  end if;

  select claimed, delivery_status
    into v_claimed, v_claim_status
    from public.claim_google_workspace_event_delivery(v_delivery_replay);
  if v_claimed or v_claim_status <> 'processed' then
    raise exception 'AT-GWE-007: completed duplicate event was claimed again';
  end if;

  select count(*) into v_count
    from public.meeting_capture_event_deliveries
   where subscription_id = (
     select id from public.meeting_capture_event_subscriptions
      where workspace_subscription_name = 'subscriptions/workspace-event-1'
   );
  if v_count <> 1 then
    raise exception 'AT-GWE-003: expected exactly one event delivery row';
  end if;

  begin
    perform * from public.accept_google_workspace_event(
      'projects/mi-acceptance/subscriptions/owner-events-push',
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
