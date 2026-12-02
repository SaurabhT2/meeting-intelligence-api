-- Wave 2 P2-06/P2-08: named, non-destructive audio clips.
-- Clip objects live in the existing private meeting-audio bucket. Metadata is owner-scoped.

create table if not exists public.meeting_audio_clips (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    label text not null check (char_length(btrim(label)) between 1 and 160),
    start_ms bigint not null check (start_ms >= 0),
    end_ms bigint not null check (end_ms > start_ms),
    content_type text not null default 'audio/wav'
        check (content_type in ('audio/wav', 'audio/mp4')),
    object_path text not null unique,
    status text not null default 'upload_pending'
        check (status in ('upload_pending', 'ready')),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    check (object_path like owner_id::text || '/' || meeting_id::text || '/clips/%')
);

create index if not exists meeting_audio_clips_owner_meeting_start_idx
    on public.meeting_audio_clips(owner_id, meeting_id, start_ms, created_at);

alter table public.meeting_audio_clips enable row level security;

create policy "Owners manage their meeting audio clips"
    on public.meeting_audio_clips for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

revoke all on table public.meeting_audio_clips from public, anon;
grant select, insert, update, delete on table public.meeting_audio_clips to authenticated, service_role;
