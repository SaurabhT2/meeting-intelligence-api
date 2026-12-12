-- Two-stage meeting intelligence: canonical, template-independent versions.
create table if not exists public.meeting_intelligence_versions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    transcript_id uuid,
    transcript_hash text not null,
    version integer generated always as identity,
    content jsonb not null,
    generated_by text not null,
    created_at timestamptz not null default now(),
    constraint meeting_intelligence_versions_meeting_owner_fkey
        foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);

create index if not exists meeting_intelligence_versions_lookup_idx
    on public.meeting_intelligence_versions
       (owner_id, meeting_id, created_at desc);

alter table public.meeting_intelligence_versions enable row level security;
revoke all privileges on public.meeting_intelligence_versions
    from public, anon, authenticated;
grant select, insert on public.meeting_intelligence_versions to service_role;
