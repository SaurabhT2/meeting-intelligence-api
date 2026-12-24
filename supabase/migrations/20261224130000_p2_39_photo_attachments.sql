-- P2-39: private, owner-scoped photo attachments for meeting records.
-- Upload and download access is issued only through short-lived signed URLs.

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'meeting-photos',
    'meeting-photos',
    false,
    10485760,
    array['image/jpeg', 'image/png', 'image/webp']::text[]
)
on conflict (id) do update
set
    name = excluded.name,
    public = false,
    file_size_limit = excluded.file_size_limit,
    allowed_mime_types = excluded.allowed_mime_types;

create table if not exists public.meeting_photo_attachments (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    filename text not null check (char_length(btrim(filename)) between 1 and 255),
    content_type text not null check (content_type in ('image/jpeg', 'image/png', 'image/webp')),
    size_bytes bigint not null check (size_bytes between 1 and 10485760),
    object_path text not null unique,
    status text not null default 'upload_pending'
        check (status in ('upload_pending', 'ready')),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    check (object_path like owner_id::text || '/' || meeting_id::text || '/photos/%')
);

create index if not exists meeting_photo_attachments_owner_meeting_created_idx
    on public.meeting_photo_attachments(owner_id, meeting_id, created_at, id);

alter table public.meeting_photo_attachments enable row level security;

create policy "Owners manage their meeting photo attachments"
    on public.meeting_photo_attachments for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

revoke all on table public.meeting_photo_attachments from public, anon;
grant select, insert, update, delete on table public.meeting_photo_attachments to authenticated, service_role;
