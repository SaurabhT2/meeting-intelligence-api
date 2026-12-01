-- W0.9 database hardening: least-privilege table grants.
-- Authenticated DML remains owner-scoped by the RLS policies created earlier.
revoke all privileges on table
    public.meetings,
    public.transcripts,
    public.meeting_artifacts,
    public.device_sync_events,
    public.transcription_jobs
from public, anon, authenticated;

grant select, insert, update, delete on table
    public.meetings,
    public.transcripts,
    public.meeting_artifacts,
    public.device_sync_events,
    public.transcription_jobs
to authenticated, service_role;

alter default privileges for role postgres in schema public
    revoke all on tables from public, anon, authenticated;
