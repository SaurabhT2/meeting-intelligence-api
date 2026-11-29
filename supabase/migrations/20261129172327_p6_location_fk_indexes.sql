-- Cover the owner/meeting/entity foreign keys introduced by Phase 6.
create index if not exists meeting_location_consents_meeting_owner_fk_idx
  on public.meeting_location_consents(meeting_id, owner_id);
create index if not exists meeting_location_consent_events_owner_fk_idx
  on public.meeting_location_consent_events(owner_id);
create index if not exists meeting_location_consent_events_meeting_owner_fk_idx
  on public.meeting_location_consent_events(meeting_id, owner_id);
create index if not exists meeting_location_entity_links_snapshot_owner_fk_idx
  on public.meeting_location_entity_links(snapshot_id, owner_id);
create index if not exists meeting_location_entity_links_entity_owner_fk_idx
  on public.meeting_location_entity_links(entity_id, owner_id);
