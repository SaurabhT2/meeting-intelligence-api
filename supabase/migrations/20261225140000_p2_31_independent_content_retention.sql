-- P2-31: independent audio, transcript and embedding retention.
-- Meeting metadata and workflow/audit history are deliberately preserved.
-- Embeddings and live-chunk transcript payloads are expired independently by the worker.

drop trigger if exists transcripts_delete_assistant_chunks on public.transcripts;

alter table public.live_chunks
    add column if not exists transcript_deleted_at timestamptz;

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

create index if not exists live_chunks_privacy_transcript_expiry_idx
    on public.live_chunks (session_id, chunk_index, owner_id, created_at)
    where transcript_deleted_at is null;

create index if not exists meeting_audio_clips_privacy_expiry_idx
    on public.meeting_audio_clips (id, owner_id, created_at);
