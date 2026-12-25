-- P2-31: independent audio, transcript and embedding retention.
-- Meeting metadata and workflow/audit history are deliberately preserved.
-- Embeddings are not cascaded from transcript deletion: their configured
-- retention window is enforced independently by PrivacyRetentionWorker.

drop trigger if exists transcripts_delete_assistant_chunks on public.transcripts;

create index if not exists transcription_jobs_privacy_audio_expiry_idx
    on public.transcription_jobs (id)
    where audio_object_path is not null and audio_object_deleted_at is null;

create index if not exists transcripts_privacy_expiry_idx
    on public.transcripts (id, owner_id, created_at);

create index if not exists meeting_assistant_chunks_privacy_expiry_idx
    on public.meeting_assistant_chunks (id, owner_id, updated_at);

grant select, update on public.transcription_jobs to service_role;
grant select, delete on public.transcripts to service_role;
grant select, delete on public.meeting_assistant_chunks to service_role;
