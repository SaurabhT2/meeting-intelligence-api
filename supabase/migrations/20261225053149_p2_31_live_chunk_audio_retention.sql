-- P2-31: include live-capture audio chunks in the independent audio retention window.
alter table public.live_chunks
    add column if not exists audio_object_deleted_at timestamptz;

create index if not exists live_chunks_privacy_audio_expiry_idx
    on public.live_chunks (session_id, chunk_index, owner_id, created_at)
    where audio_object_deleted_at is null;

grant select, update on public.live_chunks to service_role;
