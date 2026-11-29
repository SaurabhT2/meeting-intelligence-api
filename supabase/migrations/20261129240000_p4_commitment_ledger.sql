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
    source_artifact_id uuid references public.meeting_artifacts(id) on delete set null,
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
    foreign key (source_transcript_id)
        references public.transcripts(id) on delete set null,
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


-- Mutations are transactional: projection updates and ledger events commit together.
create or replace function public.review_memory_commitment(
    p_owner_id uuid,
    p_commitment_id uuid,
    p_review_state text,
    p_actor_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_row public.memory_commitments%rowtype;
begin
    if p_review_state not in ('confirmed', 'rejected') then
        raise exception 'Unsupported review state' using errcode = '22023';
    end if;

    update public.memory_commitments
       set review_state = p_review_state,
           updated_at = now()
     where id = p_commitment_id
       and owner_id = p_owner_id
    returning * into v_row;

    if not found then
        raise exception 'Commitment not found' using errcode = 'P0002';
    end if;

    insert into public.memory_commitment_events (
        owner_id, commitment_id, event_type, actor_id
    ) values (
        p_owner_id, p_commitment_id, p_review_state, p_actor_id
    );
    return to_jsonb(v_row);
end;
$$;

create or replace function public.carry_forward_memory_commitment(
    p_owner_id uuid,
    p_commitment_id uuid,
    p_to_meeting_id uuid,
    p_due_date date,
    p_set_due_date boolean,
    p_actor_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_row public.memory_commitments%rowtype;
    v_old_due_date date;
    v_old_meeting_id uuid;
begin
    if not exists (
        select 1 from public.meetings
         where id = p_to_meeting_id and owner_id = p_owner_id
    ) then
        raise exception 'Target meeting not found' using errcode = 'P0002';
    end if;

    select * into v_row
      from public.memory_commitments
     where id = p_commitment_id and owner_id = p_owner_id
     for update;
    if not found then
        raise exception 'Commitment not found' using errcode = 'P0002';
    end if;
    if v_row.review_state <> 'confirmed'
       or v_row.status in ('completed', 'cancelled') then
        raise exception 'Only confirmed unresolved commitments can be carried forward'
            using errcode = '55000';
    end if;

    if v_row.last_seen_meeting_id = p_to_meeting_id then
        raise exception 'Commitment is already linked to this meeting' using errcode = '55000';
    end if;

    v_old_due_date := v_row.due_date;
    v_old_meeting_id := v_row.last_seen_meeting_id;

    update public.memory_commitments
       set last_seen_meeting_id = p_to_meeting_id,
           last_seen_at = now(),
           due_date = case when p_set_due_date then p_due_date else due_date end,
           updated_at = now()
     where id = p_commitment_id and owner_id = p_owner_id
    returning * into v_row;

    insert into public.memory_commitment_events (
        owner_id, commitment_id, event_type, from_meeting_id, to_meeting_id,
        actor_id, metadata
    ) values (
        p_owner_id, p_commitment_id, 'carried_forward', v_old_meeting_id,
        p_to_meeting_id, p_actor_id,
        jsonb_build_object('previous_due_date', v_old_due_date,
                           'due_date', v_row.due_date)
    );

    if p_set_due_date and v_old_due_date is distinct from p_due_date then
        insert into public.memory_commitment_events (
            owner_id, commitment_id, event_type, from_meeting_id, to_meeting_id,
            actor_id, metadata
        ) values (
            p_owner_id, p_commitment_id, 'due_date_changed', v_old_meeting_id,
            p_to_meeting_id, p_actor_id,
            jsonb_build_object('previous_due_date', v_old_due_date,
                               'due_date', p_due_date)
        );
    end if;
    return to_jsonb(v_row);
end;
$$;

create or replace function public.close_memory_commitment(
    p_owner_id uuid,
    p_commitment_id uuid,
    p_closure_evidence text,
    p_actor_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_row public.memory_commitments%rowtype;
begin
    if p_closure_evidence is null or char_length(btrim(p_closure_evidence)) = 0 then
        raise exception 'Closure evidence is required' using errcode = '22023';
    end if;

    update public.memory_commitments
       set status = 'completed',
           closure_evidence = btrim(p_closure_evidence),
           closed_at = now(),
           closed_by = p_actor_id,
           updated_at = now()
     where id = p_commitment_id
       and owner_id = p_owner_id
       and review_state = 'confirmed'
       and status not in ('completed', 'cancelled')
    returning * into v_row;

    if not found then
        raise exception 'Confirmed open commitment not found' using errcode = 'P0002';
    end if;

    insert into public.memory_commitment_events (
        owner_id, commitment_id, event_type, actor_id, evidence
    ) values (
        p_owner_id, p_commitment_id, 'closed', p_actor_id, btrim(p_closure_evidence)
    );
    return to_jsonb(v_row);
end;
$$;

revoke all on function public.review_memory_commitment(uuid, uuid, text, uuid)
    from public, anon, authenticated;
revoke all on function public.carry_forward_memory_commitment(uuid, uuid, uuid, date, boolean, uuid)
    from public, anon, authenticated;
revoke all on function public.close_memory_commitment(uuid, uuid, text, uuid)
    from public, anon, authenticated;
grant execute on function public.review_memory_commitment(uuid, uuid, text, uuid)
    to service_role;
grant execute on function public.carry_forward_memory_commitment(uuid, uuid, uuid, date, boolean, uuid)
    to service_role;
grant execute on function public.close_memory_commitment(uuid, uuid, text, uuid)
    to service_role;


create or replace function public.ingest_memory_commitment(
    p_owner_id uuid,
    p_source_action_key text,
    p_description text,
    p_assignee_label text,
    p_due_date date,
    p_meeting_id uuid,
    p_transcript_id uuid,
    p_artifact_id uuid,
    p_evidence_start_seconds double precision
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_row public.memory_commitments%rowtype;
    v_created boolean := false;
begin
    insert into public.memory_commitments (
        owner_id, source_action_key, description, assignee_label, due_date,
        created_from_meeting_id, last_seen_meeting_id, source_transcript_id,
        source_artifact_id, evidence_start_seconds
    ) values (
        p_owner_id, p_source_action_key, btrim(p_description), p_assignee_label,
        p_due_date, p_meeting_id, p_meeting_id, p_transcript_id,
        p_artifact_id, p_evidence_start_seconds
    )
    on conflict (owner_id, source_action_key) do nothing
    returning * into v_row;

    if found then
        v_created := true;
        insert into public.memory_commitment_events (
            owner_id, commitment_id, event_type, from_meeting_id, to_meeting_id, metadata
        ) values (
            p_owner_id, v_row.id, 'suggested', p_meeting_id, p_meeting_id,
            jsonb_build_object('source', 'meeting_notes', 'source_key', p_source_action_key)
        );
    else
        select * into v_row
          from public.memory_commitments
         where owner_id = p_owner_id and source_action_key = p_source_action_key;
    end if;

    return jsonb_build_object('commitment', to_jsonb(v_row), 'created', v_created);
end;
$$;

revoke all on function public.ingest_memory_commitment(
    uuid, text, text, text, date, uuid, uuid, uuid, double precision
) from public, anon, authenticated;
grant execute on function public.ingest_memory_commitment(
    uuid, text, text, text, date, uuid, uuid, uuid, double precision
) to service_role;
