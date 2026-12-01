-- Phase 4: preserve explicit supersession relationships between decisions.
create table if not exists public.memory_decision_links (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    newer_decision_id uuid not null,
    superseded_decision_id uuid not null,
    relationship_type text not null default 'supersedes'
        check (relationship_type = 'supersedes'),
    change_note text not null,
    created_at timestamptz not null default now(),
    constraint memory_decision_links_not_self check (newer_decision_id <> superseded_decision_id),
    constraint memory_decision_links_newer_owner_fk
        foreign key (newer_decision_id, owner_id)
        references public.memory_decisions(id, owner_id) on delete cascade,
    constraint memory_decision_links_old_owner_fk
        foreign key (superseded_decision_id, owner_id)
        references public.memory_decisions(id, owner_id) on delete cascade,
    constraint memory_decision_links_unique
        unique (owner_id, newer_decision_id, superseded_decision_id)
);

create index if not exists memory_decision_links_old_idx
    on public.memory_decision_links(owner_id, superseded_decision_id, created_at desc);

alter table public.memory_decision_links enable row level security;
create policy "Owners read their decision links" on public.memory_decision_links
    for select to authenticated using ((select auth.uid()) = owner_id);
revoke all on public.memory_decision_links from public, anon;
grant select on public.memory_decision_links to authenticated, service_role;
grant insert, update, delete on public.memory_decision_links to service_role;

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

    select * into v_newer
      from public.memory_decisions
     where id = p_newer_decision_id and owner_id = p_owner_id
     for update;
    if not found then return null; end if;

    select * into v_previous
      from public.memory_decisions
     where id = p_superseded_decision_id and owner_id = p_owner_id
     for update;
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

    update public.memory_decisions
       set status = 'superseded',
           current_revision = current_revision + 1,
           updated_at = now()
     where id = p_superseded_decision_id and owner_id = p_owner_id
     returning * into v_previous;

    insert into public.memory_decision_revisions (
        owner_id, decision_id, revision_number, title, decision_text, status,
        change_note, source_meeting_id, source_transcript_id,
        evidence_start_seconds, evidence_end_seconds
    ) values (
        p_owner_id, v_previous.id, v_previous.current_revision,
        v_previous.title, v_previous.decision_text, v_previous.status,
        btrim(p_change_note), v_previous.source_meeting_id,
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

revoke all on function public.supersede_memory_decision(uuid,uuid,uuid,integer,text)
    from public, anon, authenticated;
grant execute on function public.supersede_memory_decision(uuid,uuid,uuid,integer,text)
    to service_role;
