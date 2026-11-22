-- Covering indexes for owner-scoped foreign keys in meeting data.
create index if not exists transcripts_meeting_owner_idx
    on public.transcripts (meeting_id, owner_id);
create index if not exists transcripts_owner_id_idx
    on public.transcripts (owner_id);
create index if not exists meeting_artifacts_meeting_owner_idx
    on public.meeting_artifacts (meeting_id, owner_id);
create index if not exists meeting_artifacts_owner_id_idx
    on public.meeting_artifacts (owner_id);
