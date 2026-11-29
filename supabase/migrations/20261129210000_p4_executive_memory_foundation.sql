-- Phase 4 foundation: owner-private executive memory and evidence-backed interaction history.
-- Additive migration only. Do not apply to production as part of this commit.

create table if not exists public.memory_entities (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    entity_type text not null check (entity_type in ('person', 'account', 'project', 'topic')),
    canonical_name text not null check (char_length(btrim(canonical_name)) between 1 and 240),
    lifecycle_state text not null default 'active'
        check (lifecycle_state in ('active', 'archived')),
    attributes jsonb not null default '{}'::jsonb
        check (jsonb_typeof(attributes) = 'object'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (id, owner_id)
);

create unique index if not exists memory_entities_owner_type_name_idx
    on public.memory_entities(owner_id, entity_type, lower(btrim(canonical_name)));
create index if not exists memory_entities_owner_updated_idx
    on public.memory_entities(owner_id, updated_at desc);

create table if not exists public.memory_entity_aliases (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    entity_id uuid not null,
    alias text not null check (char_length(btrim(alias)) between 1 and 240),
    normalized_alias text generated always as (lower(btrim(alias))) stored,
    created_at timestamptz not null default now(),
    foreign key (entity_id, owner_id)
        references public.memory_entities(id, owner_id) on delete cascade,
    unique (id, owner_id),
    unique (owner_id, entity_id, normalized_alias)
);
create index if not exists memory_entity_aliases_owner_alias_idx
    on public.memory_entity_aliases(owner_id, normalized_alias);

create table if not exists public.memory_entity_relationships (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_entity_id uuid not null,
    target_entity_id uuid not null,
    relationship_type text not null
        check (char_length(btrim(relationship_type)) between 1 and 100),
    provenance text not null default 'user'
        check (provenance in ('user', 'meeting_evidence', 'import')),
    source_meeting_id uuid,
    valid_from timestamptz,
    valid_until timestamptz,
    attributes jsonb not null default '{}'::jsonb
        check (jsonb_typeof(attributes) = 'object'),
    created_at timestamptz not null default now(),
    foreign key (source_entity_id, owner_id)
        references public.memory_entities(id, owner_id) on delete cascade,
    foreign key (target_entity_id, owner_id)
        references public.memory_entities(id, owner_id) on delete cascade,
    foreign key (source_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    check (source_entity_id <> target_entity_id),
    check (valid_until is null or valid_from is null or valid_until >= valid_from)
);
create index if not exists memory_relationships_owner_source_idx
    on public.memory_entity_relationships(owner_id, source_entity_id);
create index if not exists memory_relationships_owner_target_idx
    on public.memory_entity_relationships(owner_id, target_entity_id);

create table if not exists public.memory_observations (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    entity_id uuid,
    source_meeting_id uuid not null,
    source_transcript_id uuid,
    observation_type text not null
        check (char_length(btrim(observation_type)) between 1 and 100),
    content text not null check (char_length(btrim(content)) between 1 and 8000),
    evidence_start_seconds numeric,
    evidence_end_seconds numeric,
    confidence numeric check (confidence is null or confidence between 0 and 1),
    extraction_model text,
    prompt_version text,
    review_state text not null default 'suggested'
        check (review_state in ('suggested', 'confirmed', 'corrected', 'rejected')),
    reviewed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (entity_id, owner_id)
        references public.memory_entities(id, owner_id) on delete set null (entity_id),
    foreign key (source_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (source_transcript_id, owner_id)
        references public.transcripts(id, owner_id) on delete cascade,
    check (evidence_start_seconds is null or evidence_start_seconds >= 0),
    check (evidence_end_seconds is null or evidence_end_seconds >= 0),
    check (
        evidence_end_seconds is null
        or evidence_start_seconds is null
        or evidence_end_seconds >= evidence_start_seconds
    ),
    unique (id, owner_id)
);
create index if not exists memory_observations_owner_review_idx
    on public.memory_observations(owner_id, review_state, created_at desc);
create index if not exists memory_observations_owner_entity_idx
    on public.memory_observations(owner_id, entity_id, created_at desc);
create index if not exists memory_observations_source_meeting_idx
    on public.memory_observations(owner_id, source_meeting_id, created_at);

create table if not exists public.interaction_timeline (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    occurred_at timestamptz,
    summary text not null check (char_length(btrim(summary)) between 1 and 8000),
    metadata jsonb not null default '{}'::jsonb
        check (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    unique (id, owner_id),
    unique (meeting_id, owner_id)
);
create index if not exists interaction_timeline_owner_occurred_idx
    on public.interaction_timeline(owner_id, occurred_at desc nulls last);

create table if not exists public.interaction_timeline_entities (
    owner_id uuid not null references auth.users(id) on delete cascade,
    timeline_id uuid not null,
    entity_id uuid not null,
    created_at timestamptz not null default now(),
    primary key (timeline_id, entity_id),
    foreign key (timeline_id, owner_id)
        references public.interaction_timeline(id, owner_id) on delete cascade,
    foreign key (entity_id, owner_id)
        references public.memory_entities(id, owner_id) on delete cascade
);
create index if not exists interaction_timeline_entities_owner_entity_idx
    on public.interaction_timeline_entities(owner_id, entity_id, timeline_id);

alter table public.memory_entities enable row level security;
alter table public.memory_entity_aliases enable row level security;
alter table public.memory_entity_relationships enable row level security;
alter table public.memory_observations enable row level security;
alter table public.interaction_timeline enable row level security;
alter table public.interaction_timeline_entities enable row level security;

create policy "Owners manage their memory entities"
    on public.memory_entities for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their memory entity aliases"
    on public.memory_entity_aliases for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their memory relationships"
    on public.memory_entity_relationships for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their memory observations"
    on public.memory_observations for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their interaction timeline"
    on public.interaction_timeline for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their interaction timeline entities"
    on public.interaction_timeline_entities for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

revoke all on table public.memory_entities from public, anon;
revoke all on table public.memory_entity_aliases from public, anon;
revoke all on table public.memory_entity_relationships from public, anon;
revoke all on table public.memory_observations from public, anon;
revoke all on table public.interaction_timeline from public, anon;
revoke all on table public.interaction_timeline_entities from public, anon;

grant select, insert, update, delete on table public.memory_entities to authenticated, service_role;
grant select, insert, update, delete on table public.memory_entity_aliases to authenticated, service_role;
grant select, insert, update, delete on table public.memory_entity_relationships to authenticated, service_role;
grant select, insert, update, delete on table public.memory_observations to authenticated, service_role;
grant select, insert, update, delete on table public.interaction_timeline to authenticated, service_role;
grant select, insert, update, delete on table public.interaction_timeline_entities to authenticated, service_role;
