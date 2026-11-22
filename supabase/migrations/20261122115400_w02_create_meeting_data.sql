-- W0.2: user-owned meeting metadata and transcript records.
-- Audio binaries are intentionally not stored by this migration.
create table if not exists public.meetings (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    title text not null default 'Untitled meeting' check (char_length(title) <= 500),
    source text not null check (source in ('android', 'web', 'external_device')),
    started_at timestamptz,
    ended_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (id, owner_id),
    check (ended_at is null or started_at is null or ended_at >= started_at)
);

create table if not exists public.transcripts (
    id uuid primary key default gen_random_uuid(),
    meeting_id uuid not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    content text not null default '',
    language text,
    model text,
    source text not null check (source in ('android_offline', 'server_inference', 'manual_import')),
    is_final boolean not null default false,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    unique (id, owner_id)
);

create table if not exists public.meeting_artifacts (
    id uuid primary key default gen_random_uuid(),
    meeting_id uuid not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    artifact_type text not null check (
        artifact_type in ('summary', 'action_items', 'decisions', 'key_points', 'custom')
    ),
    content jsonb not null default '{}'::jsonb,
    generated_by text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);

-- Idempotency ledger allows Android clients to retry sync without duplicating events.
create table if not exists public.device_sync_events (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    device_id text not null check (char_length(device_id) between 1 and 200),
    client_event_id uuid not null,
    event_type text not null check (char_length(event_type) between 1 and 100),
    payload jsonb not null default '{}'::jsonb,
    received_at timestamptz not null default now(),
    unique (owner_id, client_event_id)
);

create index if not exists meetings_owner_created_idx
    on public.meetings (owner_id, created_at desc);
create index if not exists transcripts_meeting_created_idx
    on public.transcripts (meeting_id, created_at);
create index if not exists artifacts_meeting_created_idx
    on public.meeting_artifacts (meeting_id, created_at);
create index if not exists sync_events_owner_received_idx
    on public.device_sync_events (owner_id, received_at desc);

alter table public.meetings enable row level security;
alter table public.transcripts enable row level security;
alter table public.meeting_artifacts enable row level security;
alter table public.device_sync_events enable row level security;

create policy "Owners manage their meetings"
    on public.meetings for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

create policy "Owners manage their transcripts"
    on public.transcripts for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

create policy "Owners manage their meeting artifacts"
    on public.meeting_artifacts for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

create policy "Owners manage their device sync events"
    on public.device_sync_events for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

-- No public/anon policies are created. Storage buckets and audio uploads are deferred.
