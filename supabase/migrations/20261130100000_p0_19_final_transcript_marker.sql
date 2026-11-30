-- P0-19: durable link from a closed live session to its final transcript.
-- Retention must never delete live audio based on session closure alone.

alter table public.live_sessions
    add column final_transcript_id uuid,
    add column final_transcript_marked_at timestamptz,
    add constraint live_sessions_final_transcript_owner_fk
        foreign key (final_transcript_id, owner_id)
        references public.transcripts (id, owner_id)
        on delete restrict,
    add constraint live_sessions_final_transcript_marker_pair_check
        check (
            (final_transcript_id is null and final_transcript_marked_at is null)
            or
            (final_transcript_id is not null and final_transcript_marked_at is not null)
        );

create index live_sessions_final_transcript_retention_idx
    on public.live_sessions (final_transcript_marked_at, closed_at)
    where status = 'closed' and final_transcript_id is not null;

create or replace function public.mark_live_session_final_transcript(
    p_session_id uuid,
    p_transcript_id uuid
)
returns table(session_id uuid)
language plpgsql
security definer
set search_path to 'public', 'pg_temp'
as $function$
declare
    v_owner_id uuid;
    v_status text;
    v_existing_transcript_id uuid;
    v_transcript_owner_id uuid;
    v_is_final boolean;
begin
    select s.owner_id, s.status, s.final_transcript_id
      into v_owner_id, v_status, v_existing_transcript_id
      from public.live_sessions s
     where s.id = p_session_id
     for update;

    if not found then
        raise exception 'Live session does not exist';
    end if;

    if v_status <> 'closed' then
        raise exception 'Live session must be closed before final transcript marking';
    end if;

    if v_existing_transcript_id is not null then
        if v_existing_transcript_id = p_transcript_id then
            return query select p_session_id;
            return;
        end if;
        raise exception 'Live session already has a different final transcript marker';
    end if;

    select t.owner_id, t.is_final
      into v_transcript_owner_id, v_is_final
      from public.transcripts t
     where t.id = p_transcript_id;

    if not found or not coalesce(v_is_final, false) then
        raise exception 'A durable final transcript is required';
    end if;

    if v_transcript_owner_id <> v_owner_id then
        raise exception 'Final transcript owner does not match live session owner';
    end if;

    update public.live_sessions
       set final_transcript_id = p_transcript_id,
           final_transcript_marked_at = now(),
           updated_at = now()
     where id = p_session_id
       and final_transcript_id is null;

    if not found then
        raise exception 'Final transcript marker could not be persisted';
    end if;

    return query select p_session_id;
end;
$function$;

revoke all on function public.mark_live_session_final_transcript(uuid, uuid)
    from public, anon, authenticated;
grant execute on function public.mark_live_session_final_transcript(uuid, uuid)
    to service_role;
