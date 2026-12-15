-- Complete the first durable Google Meet -> MI transcript ingestion path.
-- This migration remains feature-branch only until explicitly approved.

alter table public.external_meeting_links
    alter column meeting_id drop not null;

alter table public.meeting_capture_artifacts
    add column if not exists transcript_id uuid,
    add constraint meeting_capture_artifacts_id_owner_unique unique (id, owner_id);

alter table public.meeting_capture_artifacts
    add constraint meeting_capture_artifacts_transcript_owner_fk
    foreign key (transcript_id, owner_id)
    references public.transcripts(id, owner_id) on delete set null (transcript_id);

alter table public.meetings drop constraint if exists meetings_source_check;
alter table public.meetings
    add constraint meetings_source_check
    check (source in ('android', 'web', 'external_device', 'external_provider'));

alter table public.transcripts drop constraint if exists transcripts_source_check;
alter table public.transcripts
    add constraint transcripts_source_check
    check (source in ('android_offline', 'server_inference', 'manual_import', 'external_provider'));

create or replace function public.ingest_meeting_capture_transcript(
    p_owner_id uuid,
    p_artifact_id uuid,
    p_transcript text,
    p_language text default null
) returns table(
    meeting_id uuid,
    transcript_id uuid,
    replayed boolean
)
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_artifact public.meeting_capture_artifacts%rowtype;
    v_link public.external_meeting_links%rowtype;
    v_meeting_id uuid;
    v_transcript_id uuid;
begin
    if p_owner_id is null or p_artifact_id is null then
        raise exception 'Owner and artifact are required' using errcode = '22023';
    end if;
    if p_transcript is null or length(btrim(p_transcript)) = 0
       or length(p_transcript) > 2000000 then
        raise exception 'Transcript must contain 1 to 2000000 characters'
            using errcode = '22023';
    end if;

    select * into v_artifact
      from public.meeting_capture_artifacts
     where id = p_artifact_id
       and owner_id = p_owner_id
     for update;

    if not found then
        raise exception 'Meeting capture artifact not found' using errcode = 'P0002';
    end if;
    if v_artifact.artifact_type <> 'transcript' then
        raise exception 'Artifact is not a transcript' using errcode = '22023';
    end if;

    select * into v_link
      from public.external_meeting_links
     where id = v_artifact.external_meeting_link_id
       and owner_id = p_owner_id
     for update;

    if not found or v_link.provider <> v_artifact.provider then
        raise exception 'External meeting link is unavailable' using errcode = 'P0002';
    end if;

    if v_artifact.status = 'ingested' and v_artifact.transcript_id is not null then
        return query select v_link.meeting_id, v_artifact.transcript_id, true;
        return;
    end if;
    if v_artifact.status not in ('discovered', 'queued', 'processing', 'retryable_error') then
        raise exception 'Transcript artifact is not eligible for ingestion'
            using errcode = '55000';
    end if;

    v_meeting_id := v_link.meeting_id;
    if v_meeting_id is null then
        insert into public.meetings (
            owner_id, title, source, started_at, ended_at
        ) values (
            p_owner_id,
            left(coalesce(nullif(btrim(v_link.provider_title), ''), 'Google Meet meeting'), 500),
            'external_provider',
            v_link.provider_started_at,
            v_link.provider_ended_at
        )
        returning id into v_meeting_id;

        update public.external_meeting_links
           set meeting_id = v_meeting_id,
               updated_at = now()
         where id = v_link.id
           and owner_id = p_owner_id;
    end if;

    insert into public.transcripts (
        meeting_id, owner_id, content, language, source, is_final
    ) values (
        v_meeting_id, p_owner_id, p_transcript, nullif(p_language, ''), 'external_provider', true
    )
    returning id into v_transcript_id;

    update public.meeting_capture_artifacts
       set status = 'ingested',
           transcript_id = v_transcript_id,
           content_sha256 = encode(digest(p_transcript, 'sha256'), 'hex'),
           ingested_at = now(),
           updated_at = now(),
           last_error_code = null,
           next_attempt_at = null
     where id = p_artifact_id
       and owner_id = p_owner_id;

    return query select v_meeting_id, v_transcript_id, false;
end;
$$;

revoke all on function public.ingest_meeting_capture_transcript(uuid, uuid, text, text)
    from public, anon, authenticated;
grant execute on function public.ingest_meeting_capture_transcript(uuid, uuid, text, text)
    to service_role;
