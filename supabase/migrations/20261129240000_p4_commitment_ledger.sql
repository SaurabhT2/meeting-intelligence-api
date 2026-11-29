-- Phase 4: durable Commitment Ledger linked to meeting notes action-item evidence.
-- The existing action_items are embedded in meeting_artifacts.content.notes.action_items;
-- this table normalizes only items promoted into the cross-meeting ledger.

create table if not exists public.memory_commitments (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_action_key text not null check (char_length(source_action_key) = 64),
    description text not null check (char_length(btrim(description)) between 1 and 4000),
    assignee_label text,
    due_date date,
    status text not null default 'open'
        check (status in ('open', 'in_progress', 'blocked', 'completed', 'cancelled', 'deferred')),
    review_state text not null default 'suggested'
        check (review_state in ('suggested', 'confirmed', 'rejected')),
    created_from_meeting_id uuid not null,
    last_seen_meeting_id uuid not null,
    source_transcript_id uuid,
    source_artifact_id uuid,
    evidence_start_seconds double precision
        check (evidence_start_seconds is null or evidence_start_seconds >= 0),
    closure_evidence text,
    closed_at timestamptz,
    closed_by uuid references auth.users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    last_seen_at timestamptz not null default now(),
    unique (id, owner_id),
    unique (owner_id, source_action_key),
    foreign key (created_from_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (last_seen_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (source_transcript_id, owner_id)
        references public.transcripts(id, owner_id) on delete set null,
    check (
        (status = 'completed' and closed_at is not null and closure_evidence is not null
            and char_length(btrim(closure_evidence)) > 0)
        or
        (status <> 'completed' and closed_at is null)
    )
);

create index if not exists memory_commitments_owner_status_due_idx
    on public.memory_commitments(owner_id, status, due_date);
create index if not exists memory_commitments_owner_last_seen_idx
    on public.memory_commitments(owner_id, last_seen_at desc);

create table if not exists public.memory_commitment_events (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    commitment_id uuid not null,
    event_type text not null check (
        event_type in (
            'suggested', 'confirmed', 'rejected', 'carried_forward',
            'due_date_changed', 'status_changed', 'closed', 'reopened'
        )
    ),
    from_meeting_id uuid,
    to_meeting_id uuid,
    actor_id uuid references auth.users(id) on delete set null,
    evidence text,
    metadata jsonb not null default '{}'::jsonb
        check (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz not null default now(),
    foreign key (commitment_id, owner_id)
        references public.memory_commitments(id, owner_id) on delete cascade,
    foreign key (from_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (to_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);

create index if not exists memory_commitment_events_owner_commitment_idx
    on public.memory_commitment_events(owner_id, commitment_id, created_at);

alter table public.memory_commitments enable row level security;
alter table public.memory_commitment_events enable row level security;

revoke all on table public.memory_commitments from public, anon;
revoke all on table public.memory_commitment_events from public, anon;
grant select on table public.memory_commitments to authenticated;
grant select on table public.memory_commitment_events to authenticated;
grant select, insert, update, delete on table public.memory_commitments to service_role;
grant select, insert, update, delete on table public.memory_commitment_events to service_role;

create policy "Owners read their commitments"
    on public.memory_commitments for select to authenticated
    using ((select auth.uid()) = owner_id);
create policy "Owners read their commitment events"
    on public.memory_commitment_events for select to authenticated
    using ((select auth.uid()) = owner_id);
