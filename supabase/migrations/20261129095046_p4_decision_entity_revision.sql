-- Phase 4: preserve decision-to-entity associations in the immutable revision history.
alter table public.memory_decision_revisions
    add column if not exists entity_id uuid;

create index if not exists memory_decision_revisions_entity_owner_idx
    on public.memory_decision_revisions(entity_id, owner_id);

create or replace function public.create_memory_decision(
    p_owner_id uuid,
    p_title text,
    p_decision_text text,
    p_status text default 'proposed',
    p_entity_id uuid default null,
    p_source_meeting_id uuid default null,
    p_source_transcript_id uuid default null,
    p_evidence_start_seconds numeric default null,
    p_evidence_end_seconds numeric default null,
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
        entity_id, change_note, source_meeting_id, source_transcript_id,
        evidence_start_seconds, evidence_end_seconds
    ) values (
        v_decision.owner_id, v_decision.id, 1, v_decision.title,
        v_decision.decision_text, v_decision.status, v_decision.entity_id, p_change_note,
        v_decision.source_meeting_id, v_decision.source_transcript_id,
        v_decision.evidence_start_seconds, v_decision.evidence_end_seconds
    );
    return to_jsonb(v_decision);
end;
$$;

drop function if exists public.append_memory_decision_revision(
    uuid,uuid,integer,text,text,text,text,uuid,uuid,numeric,numeric
);

create function public.append_memory_decision_revision(
    p_owner_id uuid,
    p_decision_id uuid,
    p_expected_revision integer,
    p_title text default null,
    p_decision_text text default null,
    p_status text default null,
    p_change_note text default null,
    p_source_meeting_id uuid default null,
    p_source_transcript_id uuid default null,
    p_evidence_start_seconds numeric default null,
    p_evidence_end_seconds numeric default null,
    p_entity_id uuid default null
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
        entity_id = coalesce(p_entity_id, entity_id),
        source_meeting_id = coalesce(p_source_meeting_id, source_meeting_id),
        source_transcript_id = coalesce(p_source_transcript_id, source_transcript_id),
        evidence_start_seconds = coalesce(p_evidence_start_seconds, evidence_start_seconds),
        evidence_end_seconds = coalesce(p_evidence_end_seconds, evidence_end_seconds),
        current_revision = v_next, updated_at = now()
      where id = p_decision_id and owner_id = p_owner_id
      returning * into v_decision;
    insert into public.memory_decision_revisions (
        owner_id, decision_id, revision_number, title, decision_text, status,
        entity_id, change_note, source_meeting_id, source_transcript_id,
        evidence_start_seconds, evidence_end_seconds
    ) values (
        p_owner_id, p_decision_id, v_next, v_decision.title, v_decision.decision_text,
        v_decision.status, v_decision.entity_id, p_change_note, v_decision.source_meeting_id,
        v_decision.source_transcript_id, v_decision.evidence_start_seconds,
        v_decision.evidence_end_seconds
    );
    return to_jsonb(v_decision);
end;
$$;

revoke all on function public.append_memory_decision_revision(
    uuid,uuid,integer,text,text,text,text,uuid,uuid,numeric,numeric,uuid
) from public, anon, authenticated;
grant execute on function public.append_memory_decision_revision(
    uuid,uuid,integer,text,text,text,text,uuid,uuid,numeric,numeric,uuid
) to service_role;

create or replace function public.supersede_memory_decision(
    p_owner_id uuid,
    p_newer_decision_id uuid,
    p_superseded_decision_id uuid,
    p_expected_revision integer,
    p_change_note text
) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
    v_newer public.memory_decisions;
    v_previous public.memory_decisions;
    v_link_id uuid;
begin
    if p_newer_decision_id = p_superseded_decision_id
       or p_change_note is null or char_length(btrim(p_change_note)) = 0 then
        raise exception 'Invalid decision supersession request' using errcode = '22023';
    end if;
    select * into v_newer from public.memory_decisions
     where id = p_newer_decision_id and owner_id = p_owner_id for update;
    if not found then return null; end if;
    select * into v_previous from public.memory_decisions
     where id = p_superseded_decision_id and owner_id = p_owner_id for update;
    if not found then return null; end if;
    if v_newer.status not in ('accepted', 'implemented') then
        raise exception 'The newer decision must be accepted or implemented'
            using errcode = '22023';
    end if;
    if v_previous.status not in ('accepted', 'implemented') then
        raise exception 'Only an accepted or implemented decision can be superseded'
            using errcode = '22023';
    end if;
    if v_previous.current_revision <> p_expected_revision then
        raise exception 'Decision revision conflict' using errcode = '40001';
    end if;
    insert into public.memory_decision_links (
        owner_id, newer_decision_id, superseded_decision_id, change_note
    ) values (
        p_owner_id, p_newer_decision_id, p_superseded_decision_id, btrim(p_change_note)
    ) returning id into v_link_id;
    update public.memory_decisions set
        status = 'superseded', current_revision = current_revision + 1, updated_at = now()
    where id = p_superseded_decision_id and owner_id = p_owner_id
    returning * into v_previous;
    insert into public.memory_decision_revisions (
        owner_id, decision_id, revision_number, title, decision_text, status,
        entity_id, change_note, source_meeting_id, source_transcript_id,
        evidence_start_seconds, evidence_end_seconds
    ) values (
        p_owner_id, v_previous.id, v_previous.current_revision,
        v_previous.title, v_previous.decision_text, v_previous.status,
        v_previous.entity_id, btrim(p_change_note), v_previous.source_meeting_id,
        v_previous.source_transcript_id, v_previous.evidence_start_seconds,
        v_previous.evidence_end_seconds
    );
    return jsonb_build_object(
        'link_id', v_link_id,
        'newer_decision', to_jsonb(v_newer),
        'superseded_decision', to_jsonb(v_previous)
    );
end;
$$;
