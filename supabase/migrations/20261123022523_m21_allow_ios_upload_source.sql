-- M2.1: Add iOS as a first-class source for shared server-side audio uploads.
-- Existing owner-scoped jobs and RLS remain unchanged.

alter table public.transcription_jobs
    drop constraint if exists transcription_jobs_source_check;

alter table public.transcription_jobs
    add constraint transcription_jobs_source_check
    check (source in ('android_upload', 'ios_upload', 'web_upload'));
