-- Phase 4: idempotent ingestion of proposed decisions from structured meeting notes.
alter table public.memory_decisions
    add column if not exists source_key text;

create unique index if not exists memory_decisions_owner_source_key_idx
    on public.memory_decisions(owner_id, source_key)
    where source_key is not null;

create or replace function public.ingest_memory_decision(
    p_owner_id uuid,
    p_source_key text,
    p_title text,
    p_decision_text text,
    p_source_meeting_id uuid,
    p_source_transcript_id uuid default null,
    p_evidence_start_seconds numeric default null,
    p_evidence_end_seconds numeric default null
) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
    v_decision public.memory_decisions;
    v_inserted boolean := false;
begin
    if p_source_key is null or char_length(btrim(p_source_key)) <> 64
       or p_title is null or char_length(btrim(p_title)) not between 1 and 240
       or p_decision_text is null or char_length(btrim(p_decision_text)) not between 1 and 8000 then
        raise exception 'Invalid decision ingestion payload' using errcode = '22023';
    end if;
    if p_evidence_start_seconds is not null and p_evidence_start_seconds < 0
       or p_evidence_end_seconds is not null and p_evidence_end_seconds < 0
       or p_evidence_start_seconds is not null and p_evidence_end_seconds is not null
          and p_evidence_end_seconds < p_evidence_start_seconds then
        raise exception 'Invalid decision evidence range' using errcode = '22023';
    end if;

    insert into public.memory_decisions (
        owner_id, source_key, title, decision_text, status, source_meeting_id,
        source_transcript_id, evidence_start_seconds, evidence_end_seconds
    ) values (
        p_owner_id, p_source_key, btrim(p_title), btrim(p_decision_text), 'proposed',
        p_source_meeting_id, p_source_transcript_id,
        p_evidence_start_seconds, p_evidence_end_seconds
    )
    on conflict (owner_id, source_key) where source_key is not null do nothing
    returning * into v_decision;

    if found then
        v_inserted := true;
        insert into public.memory_decision_revisions (
            owner_id, decision_id, revision_number, title, decision_text, status,
            change_note, source_meeting_id, source_transcript_id,
            evidence_start_seconds, evidence_end_seconds
        ) values (
            p_owner_id, v_decision.id, 1, v_decision.title, v_decision.decision_text,
            v_decision.status, 'Extracted from structured meeting notes',
            v_decision.source_meeting_id, v_decision.source_transcript_id,
            v_decision.evidence_start_seconds, v_decision.evidence_end_seconds
        );
    else
        select * into v_decision
          from public.memory_decisions
         where owner_id = p_owner_id and source_key = p_source_key;
    end if;
    return jsonb_build_object('decision', to_jsonb(v_decision), 'inserted', v_inserted);
end;
$$;

revoke all on function public.ingest_memory_decision(uuid,text,text,text,uuid,uuid,numeric,numeric)
    from public, anon, authenticated;
grant execute on function public.ingest_memory_decision(uuid,text,text,text,uuid,uuid,numeric,numeric)
    to service_role;
