-- Phase 4 partial-feature closure: P4-11 decision conflict candidates,
-- P4-21 strategic priority lifecycle, P4-24 escalation suggestions.
-- Additive only. Committed as source; NOT applied to any Supabase project here.
-- All writes are service-role only; authenticated users receive owner-scoped reads.

-- ---------------------------------------------------------------------------
-- P4-11: reviewable contradiction candidates detected during Decision Ledger ingestion.
-- A candidate is a suggestion. It never changes either decision. A pair is stored once
-- (decision_a_id < decision_b_id) so re-detection is idempotent and a user's
-- confirmed/dismissed review survives later extraction runs.
-- ---------------------------------------------------------------------------
create table if not exists public.memory_decision_conflicts (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    decision_a_id uuid not null,
    decision_b_id uuid not null,
    conflict_type text not null
        check (conflict_type in ('opposite_action', 'antonym', 'value_mismatch')),
    similarity numeric not null check (similarity >= 0 and similarity <= 1),
    reasons jsonb not null default '[]'::jsonb,
    review_state text not null default 'open'
        check (review_state in ('open', 'confirmed', 'dismissed')),
    detected_by text not null default 'rules-v1' check (char_length(detected_by) <= 80),
    reviewed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (decision_a_id < decision_b_id),
    foreign key (decision_a_id, owner_id)
        references public.memory_decisions(id, owner_id) on delete cascade,
    foreign key (decision_b_id, owner_id)
        references public.memory_decisions(id, owner_id) on delete cascade,
    unique (owner_id, decision_a_id, decision_b_id)
);
create index if not exists memory_decision_conflicts_owner_state_idx
    on public.memory_decision_conflicts(owner_id, review_state, created_at desc);
create index if not exists memory_decision_conflicts_decision_b_idx
    on public.memory_decision_conflicts(decision_b_id, owner_id);

-- ---------------------------------------------------------------------------
-- P4-21: strategic priorities with an explicit lifecycle and append-only history.
-- ---------------------------------------------------------------------------
create table if not exists public.memory_priorities (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    title text not null check (char_length(btrim(title)) between 1 and 240),
    description text check (description is null or char_length(description) <= 4000),
    status text not null default 'proposed'
        check (status in ('proposed', 'active', 'at_risk', 'paused', 'achieved', 'dropped')),
    target_date date,
    entity_id uuid,
    status_changed_at timestamptz not null default now(),
    closed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (entity_id, owner_id)
        references public.memory_entities(id, owner_id) on delete set null (entity_id),
    unique (id, owner_id)
);
create index if not exists memory_priorities_owner_status_idx
    on public.memory_priorities(owner_id, status, updated_at desc);
create index if not exists memory_priorities_entity_idx
    on public.memory_priorities(entity_id, owner_id);

create table if not exists public.memory_priority_events (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    priority_id uuid not null,
    from_status text,
    to_status text not null
        check (to_status in ('proposed', 'active', 'at_risk', 'paused', 'achieved', 'dropped')),
    note text check (note is null or char_length(note) <= 2000),
    created_at timestamptz not null default now(),
    foreign key (priority_id, owner_id)
        references public.memory_priorities(id, owner_id) on delete cascade
);
create index if not exists memory_priority_events_priority_idx
    on public.memory_priority_events(owner_id, priority_id, created_at);

create or replace function public.create_memory_priority(
    p_owner_id uuid, p_title text, p_description text default null,
    p_target_date date default null, p_entity_id uuid default null
) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare v_priority public.memory_priorities;
begin
    if p_title is null or char_length(btrim(p_title)) not between 1 and 240 then
        raise exception 'Invalid priority title' using errcode = '22023';
    end if;
    insert into public.memory_priorities (owner_id, title, description, target_date, entity_id)
    values (p_owner_id, btrim(p_title), nullif(btrim(coalesce(p_description, '')), ''),
            p_target_date, p_entity_id)
    returning * into v_priority;
    insert into public.memory_priority_events (owner_id, priority_id, from_status, to_status, note)
    values (v_priority.owner_id, v_priority.id, null, v_priority.status, 'Priority created');
    return to_jsonb(v_priority);
end;
$$;

-- Atomic, optimistic status transition. Terminal states (achieved, dropped) cannot be reopened;
-- create a new priority instead so history stays truthful.
create or replace function public.transition_memory_priority(
    p_owner_id uuid, p_priority_id uuid, p_expected_status text,
    p_to_status text, p_note text default null
) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
    v_priority public.memory_priorities;
    v_allowed boolean;
begin
    select * into v_priority from public.memory_priorities
    where id = p_priority_id and owner_id = p_owner_id for update;
    if not found then
        return null;
    end if;
    if v_priority.status <> p_expected_status then
        -- PT409 makes PostgREST answer HTTP 409 immediately. SQLSTATE 40001 is treated as a
        -- retryable serialization failure, so the request hangs instead of failing.
        raise exception 'Priority status changed' using errcode = 'PT409';
    end if;
    v_allowed := case v_priority.status
        when 'proposed' then p_to_status in ('active', 'dropped')
        when 'active'   then p_to_status in ('at_risk', 'paused', 'achieved', 'dropped')
        when 'at_risk'  then p_to_status in ('active', 'paused', 'achieved', 'dropped')
        when 'paused'   then p_to_status in ('active', 'dropped')
        else false
    end;
    if not v_allowed then
        raise exception 'Invalid priority transition' using errcode = '22023';
    end if;
    update public.memory_priorities
       set status = p_to_status,
           status_changed_at = now(),
           closed_at = case when p_to_status in ('achieved', 'dropped') then now() else null end,
           updated_at = now()
     where id = v_priority.id and owner_id = p_owner_id
    returning * into v_priority;
    insert into public.memory_priority_events (owner_id, priority_id, from_status, to_status, note)
    values (p_owner_id, v_priority.id, p_expected_status, p_to_status,
            nullif(btrim(coalesce(p_note, '')), ''));
    return to_jsonb(v_priority);
end;
$$;

-- ---------------------------------------------------------------------------
-- P4-24: commitment/decision/priority escalation suggestions. Suggestions only: nothing
-- is sent externally. source_key makes generation idempotent, and a dismissed or resolved
-- suggestion is not regenerated for the same subject and trigger.
-- ---------------------------------------------------------------------------
create table if not exists public.memory_escalations (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_key text not null check (char_length(source_key) between 1 and 200),
    trigger_type text not null check (trigger_type in (
        'overdue_commitment', 'repeated_carry_forward', 'stale_decision',
        'decision_conflict', 'priority_at_risk')),
    severity text not null check (severity in ('medium', 'high')),
    subject_type text not null check (subject_type in ('commitment', 'decision', 'priority')),
    subject_id uuid not null,
    title text not null check (char_length(btrim(title)) between 1 and 240),
    rationale text not null check (char_length(rationale) <= 4000),
    evidence jsonb not null default '{}'::jsonb,
    suggested_recipient text check (suggested_recipient is null
        or char_length(suggested_recipient) <= 240),
    suggested_message text check (suggested_message is null
        or char_length(suggested_message) <= 4000),
    state text not null default 'suggested'
        check (state in ('suggested', 'accepted', 'dismissed', 'resolved')),
    state_note text check (state_note is null or char_length(state_note) <= 2000),
    state_changed_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    unique (owner_id, source_key)
);
create index if not exists memory_escalations_owner_state_idx
    on public.memory_escalations(owner_id, state, created_at desc);

-- ---------------------------------------------------------------------------
-- RLS: owner-scoped reads; service role performs all writes.
-- ---------------------------------------------------------------------------
alter table public.memory_decision_conflicts enable row level security;
alter table public.memory_priorities enable row level security;
alter table public.memory_priority_events enable row level security;
alter table public.memory_escalations enable row level security;

create policy "Owners read their decision conflicts" on public.memory_decision_conflicts
    for select to authenticated using (owner_id = (select auth.uid()));
create policy "Owners read their priorities" on public.memory_priorities
    for select to authenticated using (owner_id = (select auth.uid()));
create policy "Owners read their priority events" on public.memory_priority_events
    for select to authenticated using (owner_id = (select auth.uid()));
create policy "Owners read their escalations" on public.memory_escalations
    for select to authenticated using (owner_id = (select auth.uid()));

revoke all on public.memory_decision_conflicts, public.memory_priorities,
    public.memory_priority_events, public.memory_escalations from public, anon;
grant select on public.memory_decision_conflicts, public.memory_priorities,
    public.memory_priority_events, public.memory_escalations to authenticated;
grant select, insert, update, delete on public.memory_decision_conflicts,
    public.memory_priorities, public.memory_priority_events, public.memory_escalations
    to service_role;

revoke all on function public.create_memory_priority(uuid,text,text,date,uuid)
    from public, anon, authenticated;
revoke all on function public.transition_memory_priority(uuid,uuid,text,text,text)
    from public, anon, authenticated;
grant execute on function public.create_memory_priority(uuid,text,text,date,uuid) to service_role;
grant execute on function public.transition_memory_priority(uuid,uuid,text,text,text)
    to service_role;


-- P4-23: owner-scoped review state for cross-meeting risk candidates.
-- Review records are separate from source commitments/decisions/priorities/observations.
create table if not exists public.memory_risk_reviews (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_key text not null check (char_length(source_key) between 1 and 500),
    risk_type text not null check (risk_type in (
        'overdue_commitment', 'repeated_carry_forward', 'stale_decision',
        'decision_conflict', 'priority_at_risk', 'recurring_risk'
    )),
    state text not null check (state in ('dismissed', 'resolved')),
    note text check (note is null or char_length(note) <= 2000),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (owner_id, source_key)
);
create index if not exists memory_risk_reviews_owner_updated_idx
    on public.memory_risk_reviews(owner_id, updated_at desc);
alter table public.memory_risk_reviews enable row level security;
revoke all on public.memory_risk_reviews from anon, authenticated;
grant select on public.memory_risk_reviews to authenticated;
grant select, insert, update, delete on public.memory_risk_reviews to service_role;
drop policy if exists memory_risk_reviews_owner_read on public.memory_risk_reviews;
create policy memory_risk_reviews_owner_read
    on public.memory_risk_reviews for select to authenticated
    using (owner_id = (select auth.uid()));
