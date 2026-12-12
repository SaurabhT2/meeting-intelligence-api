-- Two-stage meeting intelligence: canonical, template-independent versions.
create table if not exists public.meeting_intelligence_versions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    transcript_id uuid,
    source_fingerprint text not null,
    version integer not null,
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

create or replace function public.assign_meeting_intelligence_version()
returns trigger
language plpgsql
set search_path = pg_catalog, public, pg_temp
as $$
begin
    perform pg_advisory_xact_lock(
        hashtextextended(
            new.owner_id::text || ':' || new.meeting_id::text || ':' || new.source_fingerprint,
            0
        )
    );
    select coalesce(max(version), 0) + 1
      into new.version
      from public.meeting_intelligence_versions
     where owner_id = new.owner_id
       and meeting_id = new.meeting_id
       and source_fingerprint = new.source_fingerprint;
    return new;
end;
$$;

create trigger meeting_intelligence_versions_assign_version
before insert on public.meeting_intelligence_versions
for each row execute function public.assign_meeting_intelligence_version();
