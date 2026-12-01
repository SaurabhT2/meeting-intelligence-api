-- Phase 2: meeting organisation and editable transcript support.
-- Additive only; this migration is not applied to production by the code change.

create table if not exists public.meeting_folders (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    name text not null check (char_length(btrim(name)) between 1 and 120),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (id, owner_id),
    unique (owner_id, name)
);

create table if not exists public.meeting_folder_assignments (
    meeting_id uuid not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    folder_id uuid not null,
    created_at timestamptz not null default now(),
    primary key (meeting_id, owner_id),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (folder_id, owner_id)
        references public.meeting_folders(id, owner_id) on delete cascade
);
create index if not exists meeting_folder_assignments_folder_idx
    on public.meeting_folder_assignments(owner_id, folder_id);

create table if not exists public.meeting_tags (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    name text not null check (char_length(btrim(name)) between 1 and 60),
    color text check (color is null or color ~ '^#[0-9A-Fa-f]{6}$'),
    created_at timestamptz not null default now(),
    unique (id, owner_id),
    unique (owner_id, name)
);

create table if not exists public.meeting_tag_assignments (
    meeting_id uuid not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    tag_id uuid not null,
    created_at timestamptz not null default now(),
    primary key (meeting_id, tag_id),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (tag_id, owner_id)
        references public.meeting_tags(id, owner_id) on delete cascade
);
create index if not exists meeting_tag_assignments_owner_meeting_idx
    on public.meeting_tag_assignments(owner_id, meeting_id);

alter table public.meeting_folders enable row level security;
alter table public.meeting_folder_assignments enable row level security;
alter table public.meeting_tags enable row level security;
alter table public.meeting_tag_assignments enable row level security;

create policy "Owners manage their meeting folders"
    on public.meeting_folders for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their meeting folder assignments"
    on public.meeting_folder_assignments for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their meeting tags"
    on public.meeting_tags for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their meeting tag assignments"
    on public.meeting_tag_assignments for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

revoke all on table public.meeting_folders from public, anon;
revoke all on table public.meeting_folder_assignments from public, anon;
revoke all on table public.meeting_tags from public, anon;
revoke all on table public.meeting_tag_assignments from public, anon;
grant select, insert, update, delete on table public.meeting_folders to authenticated, service_role;
grant select, insert, update, delete on table public.meeting_folder_assignments to authenticated, service_role;
grant select, insert, update, delete on table public.meeting_tags to authenticated, service_role;
grant select, insert, update, delete on table public.meeting_tag_assignments to authenticated, service_role;
