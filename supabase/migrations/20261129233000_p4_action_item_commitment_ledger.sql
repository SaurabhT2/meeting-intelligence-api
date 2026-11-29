-- The live Whisper project already has this table. Keep its original schema in
-- version control so fresh environments also have the operational source of truth.
create table if not exists public.action_items (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    text text not null check (char_length(text) between 1 and 4000),
    assignee text,
    due_date date,
    status text not null default 'open'
        check (status in ('open', 'done', 'dropped')),
    evidence_start_seconds numeric
        check (evidence_start_seconds is null or evidence_start_seconds >= 0),
    carried_from uuid,
    carried_to uuid,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    completed_at timestamptz,
    unique (id, owner_id),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (carried_from, owner_id)
        references public.action_items(id, owner_id) on delete set null (carried_from),
    foreign key (carried_to, owner_id)
        references public.action_items(id, owner_id) on delete set null (carried_to)
);

create index if not exists action_items_meeting_owner_idx
    on public.action_items(meeting_id, owner_id);
create index if not exists action_items_owner_status_due_idx
    on public.action_items(owner_id, status, due_date);
create index if not exists action_items_carried_from_owner_idx
    on public.action_items(carried_from, owner_id);
create index if not exists action_items_carried_to_owner_idx
    on public.action_items(carried_to, owner_id);

alter table public.action_items enable row level security;
grant select, insert, update, delete on public.action_items to authenticated;
grant select, insert, update, delete on public.action_items to service_role;

do $do$
begin
    if not exists (
        select 1 from pg_policies
         where schemaname = 'public'
           and tablename = 'action_items'
           and policyname = 'Owners manage their action items'
    ) then
        create policy "Owners manage their action items"
            on public.action_items for all to authenticated
            using ((select auth.uid()) = owner_id)
            with check ((select auth.uid()) = owner_id);
    end if;
end;
$do$;

-- Phase 4 Commitment Ledger integration.
-- Extend the existing public.action_items table; do not create a parallel task store.

alter table public.action_items add column if not exists carried_to uuid;

do $do$
begin
    if not exists (
        select 1 from pg_constraint
         where conrelid = 'public.action_items'::regclass
           and conname = 'action_items_carried_to_owner_id_fkey'
    ) then
        alter table public.action_items
            add constraint action_items_carried_to_owner_id_fkey
            foreign key (carried_to, owner_id)
            references public.action_items(id, owner_id)
            on delete set null (carried_to);
    end if;
end;
$do$;

alter table public.action_items
    add column if not exists source_key text
        check (source_key is null or char_length(source_key) = 64),
    add column if not exists review_state text not null default 'confirmed'
        check (review_state in ('suggested', 'confirmed', 'rejected')),
    add column if not exists closure_evidence text
        check (closure_evidence is null or char_length(closure_evidence) <= 4000),
    add column if not exists closed_by uuid references auth.users(id) on delete set null;

create unique index if not exists action_items_owner_source_key_uidx
    on public.action_items(owner_id, source_key)
    where source_key is not null;

create index if not exists action_items_owner_status_due_idx
    on public.action_items(owner_id, status, due_date);

create table if not exists public.action_item_events (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    action_item_id uuid not null,
    event_type text not null check (
        event_type in (
            'created', 'confirmed', 'rejected', 'carried_forward',
            'due_date_changed', 'status_changed', 'closed', 'reopened'
        )
    ),
    from_action_item_id uuid,
    to_action_item_id uuid,
    from_meeting_id uuid,
    to_meeting_id uuid,
    actor_id uuid references auth.users(id) on delete set null,
    evidence text,
    metadata jsonb not null default '{}'::jsonb
        check (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz not null default now(),
    foreign key (action_item_id, owner_id)
        references public.action_items(id, owner_id) on delete cascade,
    foreign key (from_action_item_id, owner_id)
        references public.action_items(id, owner_id) on delete set null (from_action_item_id),
    foreign key (to_action_item_id, owner_id)
        references public.action_items(id, owner_id) on delete set null (to_action_item_id),
    foreign key (from_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (to_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);

create index if not exists action_item_events_owner_item_created_idx
    on public.action_item_events(owner_id, action_item_id, created_at);
create index if not exists action_item_events_from_item_owner_idx
    on public.action_item_events(from_action_item_id, owner_id);
create index if not exists action_item_events_to_item_owner_idx
    on public.action_item_events(to_action_item_id, owner_id);
create index if not exists action_item_events_from_meeting_owner_idx
    on public.action_item_events(from_meeting_id, owner_id);
create index if not exists action_item_events_to_meeting_owner_idx
    on public.action_item_events(to_meeting_id, owner_id);

alter table public.action_item_events enable row level security;
revoke all on table public.action_item_events from public, anon;
grant select on table public.action_item_events to authenticated;
grant select, insert, update, delete on table public.action_item_events to service_role;

create policy "Owners read their action item events"
    on public.action_item_events for select to authenticated
    using ((select auth.uid()) = owner_id);

-- Functions are SECURITY INVOKER: the service-role worker calls them server-side.
-- Authenticated/anon roles cannot execute them; owner_id is supplied only by trusted API code.

create or replace function public.ingest_action_item_commitment(
    p_owner_id uuid,
    p_meeting_id uuid,
    p_text text,
    p_assignee text,
    p_due_date date,
    p_evidence_start_seconds numeric,
    p_source_key text
)
returns jsonb
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    v_row public.action_items%rowtype;
    v_created boolean := false;
begin
    if p_text is null or char_length(btrim(p_text)) = 0 then
        raise exception 'Action item text is required' using errcode = '22023';
    end if;
    if p_source_key is null or char_length(p_source_key) <> 64 then
        raise exception 'A SHA-256 source key is required' using errcode = '22023';
    end if;

    insert into public.action_items (
        owner_id, meeting_id, text, assignee, due_date,
        status, evidence_start_seconds, source_key, review_state
    ) values (
        p_owner_id, p_meeting_id, btrim(p_text), p_assignee, p_due_date,
        'open', p_evidence_start_seconds, p_source_key, 'suggested'
    )
    on conflict (owner_id, source_key) where source_key is not null do nothing
    returning * into v_row;

    if found then
        v_created := true;
        insert into public.action_item_events (
            owner_id, action_item_id, event_type, from_meeting_id, to_meeting_id,
            metadata
        ) values (
            p_owner_id, v_row.id, 'created', p_meeting_id, p_meeting_id,
            jsonb_build_object('source', 'meeting_notes', 'source_key', p_source_key)
        );
    else
        select * into v_row
          from public.action_items
         where owner_id = p_owner_id and source_key = p_source_key;
    end if;

    return jsonb_build_object('action_item', to_jsonb(v_row), 'created', v_created);
end;
$$;

create or replace function public.review_action_item_commitment(
    p_owner_id uuid,
    p_action_item_id uuid,
    p_review_state text,
    p_actor_id uuid
)
returns jsonb
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    v_row public.action_items%rowtype;
begin
    if p_review_state is null or p_review_state not in ('confirmed', 'rejected') then
        raise exception 'Unsupported review state' using errcode = '22023';
    end if;

    select * into v_row
      from public.action_items
     where id = p_action_item_id and owner_id = p_owner_id
     for update;

    if not found then
        raise exception 'Action item not found' using errcode = 'P0002';
    end if;
    if v_row.review_state <> 'suggested' or v_row.carried_to is not null then
        raise exception 'Action item has already been reviewed or carried forward'
            using errcode = '55000';
    end if;

    update public.action_items
       set review_state = p_review_state,
           status = case when p_review_state = 'rejected' then 'dropped' else status end,
           updated_at = now()
     where id = p_action_item_id and owner_id = p_owner_id
    returning * into v_row;

    insert into public.action_item_events (
        owner_id, action_item_id, event_type, actor_id
    ) values (
        p_owner_id, p_action_item_id, p_review_state, p_actor_id
    );
    return to_jsonb(v_row);
end;
$$;

create or replace function public.carry_forward_action_item_commitment(
    p_owner_id uuid,
    p_action_item_id uuid,
    p_to_meeting_id uuid,
    p_due_date date,
    p_set_due_date boolean,
    p_actor_id uuid
)
returns jsonb
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    v_source public.action_items%rowtype;
    v_carried public.action_items%rowtype;
begin
    select * into v_source
      from public.action_items
     where id = p_action_item_id and owner_id = p_owner_id
     for update;

    if not found then
        raise exception 'Action item not found' using errcode = 'P0002';
    end if;
    if not exists (
        select 1 from public.meetings
         where id = p_to_meeting_id and owner_id = p_owner_id
    ) then
        raise exception 'Target meeting not found' using errcode = 'P0002';
    end if;
    if v_source.review_state <> 'confirmed'
       or v_source.status <> 'open'
       or v_source.carried_to is not null then
        raise exception 'Only confirmed open commitments can be carried forward'
            using errcode = '55000';
    end if;
    if v_source.meeting_id = p_to_meeting_id then
        raise exception 'Action item is already linked to this meeting' using errcode = '55000';
    end if;

    insert into public.action_items (
        owner_id, meeting_id, text, assignee, due_date,
        status, carried_from, review_state
    ) values (
        p_owner_id, p_to_meeting_id, v_source.text, v_source.assignee,
        case when p_set_due_date then p_due_date else v_source.due_date end,
        'open', v_source.id, 'confirmed'
    )
    returning * into v_carried;

    update public.action_items
       set carried_to = v_carried.id,
           updated_at = now()
     where id = v_source.id and owner_id = p_owner_id;

    insert into public.action_item_events (
        owner_id, action_item_id, event_type, from_action_item_id, to_action_item_id,
        from_meeting_id, to_meeting_id, actor_id, metadata
    ) values (
        p_owner_id, v_carried.id, 'carried_forward', v_source.id, v_carried.id,
        v_source.meeting_id, p_to_meeting_id, p_actor_id,
        jsonb_build_object(
            'previous_due_date', v_source.due_date,
            'due_date', v_carried.due_date
        )
    );

    if p_set_due_date and v_source.due_date is distinct from p_due_date then
        insert into public.action_item_events (
            owner_id, action_item_id, event_type, from_action_item_id, to_action_item_id,
            from_meeting_id, to_meeting_id, actor_id, metadata
        ) values (
            p_owner_id, v_carried.id, 'due_date_changed', v_source.id, v_carried.id,
            v_source.meeting_id, p_to_meeting_id, p_actor_id,
            jsonb_build_object('previous_due_date', v_source.due_date, 'due_date', p_due_date)
        );
    end if;

    return to_jsonb(v_carried);
end;
$$;

create or replace function public.close_action_item_commitment(
    p_owner_id uuid,
    p_action_item_id uuid,
    p_closure_evidence text,
    p_actor_id uuid
)
returns jsonb
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    v_row public.action_items%rowtype;
begin
    if p_closure_evidence is null or char_length(btrim(p_closure_evidence)) = 0 then
        raise exception 'Closure evidence is required' using errcode = '22023';
    end if;

    update public.action_items
       set status = 'done',
           completed_at = now(),
           closure_evidence = btrim(p_closure_evidence),
           closed_by = p_actor_id,
           updated_at = now()
     where id = p_action_item_id
       and owner_id = p_owner_id
       and review_state = 'confirmed'
       and status = 'open'
       and carried_to is null
    returning * into v_row;

    if not found then
        raise exception 'Confirmed open action item not found' using errcode = 'P0002';
    end if;

    insert into public.action_item_events (
        owner_id, action_item_id, event_type, actor_id, evidence
    ) values (
        p_owner_id, p_action_item_id, 'closed', p_actor_id, btrim(p_closure_evidence)
    );
    return to_jsonb(v_row);
end;
$$;

revoke all on function public.ingest_action_item_commitment(uuid, uuid, text, text, date, numeric, text)
    from public, anon, authenticated;
revoke all on function public.review_action_item_commitment(uuid, uuid, text, uuid)
    from public, anon, authenticated;
revoke all on function public.carry_forward_action_item_commitment(uuid, uuid, uuid, date, boolean, uuid)
    from public, anon, authenticated;
revoke all on function public.close_action_item_commitment(uuid, uuid, text, uuid)
    from public, anon, authenticated;

grant execute on function public.ingest_action_item_commitment(uuid, uuid, text, text, date, numeric, text)
    to service_role;
grant execute on function public.review_action_item_commitment(uuid, uuid, text, uuid)
    to service_role;
grant execute on function public.carry_forward_action_item_commitment(uuid, uuid, uuid, date, boolean, uuid)
    to service_role;
grant execute on function public.close_action_item_commitment(uuid, uuid, text, uuid)
    to service_role;
