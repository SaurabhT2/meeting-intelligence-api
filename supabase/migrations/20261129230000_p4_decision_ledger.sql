-- Phase 4 Decision Ledger: mutable current projection plus immutable revision history.
-- Additive only. This migration is committed as source and is NOT applied to Supabase here.

create table if not exists public.memory_decisions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    title text not null check (char_length(btrim(title)) between 1 and 240),
    decision_text text not null check (char_length(btrim(decision_text)) between 1 and 8000),
    status text not null default 'proposed'
        check (status in ('proposed', 'accepted', 'rejected', 'superseded', 'reversed', 'implemented')),
    current_revision integer not null default 1 check (current_revision >= 1),
    entity_id uuid,
    source_meeting_id uuid,
    source_transcript_id uuid,
    evidence_start_seconds numeric check (evidence_start_seconds is null or evidence_start_seconds >= 0),
    evidence_end_seconds numeric check (evidence_end_seconds is null or evidence_end_seconds >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (entity_id, owner_id)
        references public.memory_entities(id, owner_id) on delete set null (entity_id),
    foreign key (source_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (source_transcript_id, owner_id)
        references public.transcripts(id, owner_id) on delete cascade,
    unique (id, owner_id),
    check (evidence_end_seconds is null or evidence_start_seconds is null
        or evidence_end_seconds >= evidence_start_seconds)
);
create index if not exists memory_decisions_owner_status_updated_idx
    on public.memory_decisions(owner_id, status, updated_at desc);

create table if not exists public.memory_decision_revisions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    decision_id uuid not null,
    revision_number integer not null check (revision_number >= 1),
    title text not null check (char_length(btrim(title)) between 1 and 240),
    decision_text text not null check (char_length(btrim(decision_text)) between 1 and 8000),
    status text not null check (status in ('proposed', 'accepted', 'rejected', 'superseded', 'reversed', 'implemented')),
    change_note text,
    source_meeting_id uuid,
    source_transcript_id uuid,
    evidence_start_seconds numeric,
    evidence_end_seconds numeric,
    created_at timestamptz not null default now(),
    foreign key (decision_id, owner_id)
        references public.memory_decisions(id, owner_id) on delete cascade,
    foreign key (source_meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (source_transcript_id, owner_id)
        references public.transcripts(id, owner_id) on delete cascade,
    unique (decision_id, revision_number),
    check (evidence_start_seconds is null or evidence_start_seconds >= 0),
    check (evidence_end_seconds is null or evidence_end_seconds >= 0),
    check (evidence_end_seconds is null or evidence_start_seconds is null
        or evidence_end_seconds >= evidence_start_seconds)
);
create index if not exists memory_decision_revisions_owner_decision_idx
    on public.memory_decision_revisions(owner_id, decision_id, revision_number desc);

create or replace function public.reject_memory_decision_revision_mutation()
returns trigger language plpgsql as $$
begin
    if tg_op = 'DELETE' and pg_trigger_depth() > 1 then
        return old; -- Permit parent/owner cascade for privacy deletion.
    end if;
    raise exception 'Decision revisions are append-only';
end;
$$;

drop trigger if exists memory_decision_revisions_immutable on public.memory_decision_revisions;
create trigger memory_decision_revisions_immutable
before update or delete on public.memory_decision_revisions
for each row execute function public.reject_memory_decision_revision_mutation();

create or replace function public.create_memory_decision(
    p_owner_id uuid, p_title text, p_decision_text text,
    p_status text default 'proposed', p_entity_id uuid default null,
    p_source_meeting_id uuid default null, p_source_transcript_id uuid default null,
    p_evidence_start_seconds numeric default null, p_evidence_end_seconds numeric default null,
    p_change_note text default null
) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare v_decision public.memory_decisions;
begin
    if p_title is null or char_length(btrim(p_title)) not between 1 and 240
       or p_decision_text is null or char_length(btrim(p_decision_text)) not between 1 and 8000 then
        raise exception 'Invalid decision title or text' using errcode = '22023';
    end if;
    insert into public.memory_decisions (
        owner_id, title, decision_text, status, entity_id, source_meeting_id,
        source_transcript_id, evidence_start_seconds, evidence_end_seconds
    ) values (
        p_owner_id, btrim(p_title), btrim(p_decision_text), coalesce(p_status, 'proposed'),
        p_entity_id, p_source_meeting_id, p_source_transcript_id,
        p_evidence_start_seconds, p_evidence_end_seconds
    ) returning * into v_decision;
    insert into public.memory_decision_revisions (
        owner_id, decision_id, revision_number, title, decision_text, status,
        change_note, source_meeting_id, source_transcript_id,
        evidence_start_seconds, evidence_end_seconds
    ) values (
        v_decision.owner_id, v_decision.id, 1, v_decision.title,
        v_decision.decision_text, v_decision.status, p_change_note,
        v_decision.source_meeting_id, v_decision.source_transcript_id,
        v_decision.evidence_start_seconds, v_decision.evidence_end_seconds
    );
    return to_jsonb(v_decision);
end;
$$;

create or replace function public.append_memory_decision_revision(
    p_owner_id uuid, p_decision_id uuid, p_expected_revision integer,
    p_title text default null, p_decision_text text default null,
    p_status text default null, p_change_note text default null,
    p_source_meeting_id uuid default null, p_source_transcript_id uuid default null,
    p_evidence_start_seconds numeric default null, p_evidence_end_seconds numeric default null
) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare v_decision public.memory_decisions; v_next integer;
begin
    select * into v_decision from public.memory_decisions
      where id = p_decision_id and owner_id = p_owner_id for update;
    if not found then return null; end if;
    if v_decision.current_revision <> p_expected_revision then
        raise exception 'Decision revision conflict' using errcode = '40001';
    end if;
    v_next := v_decision.current_revision + 1;
    update public.memory_decisions set
        title = coalesce(nullif(btrim(p_title), ''), title),
        decision_text = coalesce(nullif(btrim(p_decision_text), ''), decision_text),
        status = coalesce(p_status, status),
        source_meeting_id = coalesce(p_source_meeting_id, source_meeting_id),
        source_transcript_id = coalesce(p_source_transcript_id, source_transcript_id),
        evidence_start_seconds = coalesce(p_evidence_start_seconds, evidence_start_seconds),
        evidence_end_seconds = coalesce(p_evidence_end_seconds, evidence_end_seconds),
        current_revision = v_next, updated_at = now()
      where id = p_decision_id and owner_id = p_owner_id
      returning * into v_decision;
    insert into public.memory_decision_revisions (
        owner_id, decision_id, revision_number, title, decision_text, status,
        change_note, source_meeting_id, source_transcript_id,
        evidence_start_seconds, evidence_end_seconds
    ) values (
        p_owner_id, p_decision_id, v_next, v_decision.title, v_decision.decision_text,
        v_decision.status, p_change_note, v_decision.source_meeting_id,
        v_decision.source_transcript_id, v_decision.evidence_start_seconds,
        v_decision.evidence_end_seconds
    );
    return to_jsonb(v_decision);
end;
$$;

alter table public.memory_decisions enable row level security;
alter table public.memory_decision_revisions enable row level security;
create policy "Owners read and manage their decisions" on public.memory_decisions
    for all to authenticated using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners read their decision revisions" on public.memory_decision_revisions
    for select to authenticated using ((select auth.uid()) = owner_id);
revoke all on public.memory_decisions, public.memory_decision_revisions from public, anon;
grant select, insert, update, delete on public.memory_decisions to authenticated, service_role;
grant select on public.memory_decision_revisions to authenticated, service_role;
revoke all on function public.create_memory_decision(uuid,text,text,text,uuid,uuid,uuid,numeric,numeric,text) from public, anon, authenticated;
revoke all on function public.append_memory_decision_revision(uuid,uuid,integer,text,text,text,text,uuid,uuid,numeric,numeric) from public, anon, authenticated;
grant execute on function public.create_memory_decision(uuid,text,text,text,uuid,uuid,uuid,numeric,numeric,text) to service_role;
grant execute on function public.append_memory_decision_revision(uuid,uuid,integer,text,text,text,text,uuid,uuid,numeric,numeric) to service_role;
