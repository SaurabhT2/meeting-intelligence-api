-- M1/M2: track cleanup of expired or cancelled transcription audio uploads.
-- Signed-upload tokens are valid for two hours; the worker applies an additional
-- grace period before expiring incomplete uploads or deleting cancelled objects.

alter table public.transcription_jobs
    add column if not exists audio_object_deleted_at timestamptz;

create index if not exists transcription_jobs_upload_cleanup_idx
    on public.transcription_jobs (created_at)
    where status in ('upload_pending', 'cancelled')
      and audio_object_path is not null
      and audio_object_deleted_at is null;

grant select, update on public.transcription_jobs to service_role;
