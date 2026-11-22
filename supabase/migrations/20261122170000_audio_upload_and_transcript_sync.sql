-- W0.5/W0.6: private audio upload lifecycle, local inference completion,
-- durable transcript persistence, and idempotent Android offline sync.
-- Apply only to the dedicated Whisper Supabase project after review.

alter table public.transcription_jobs
    drop constraint if exists transcription_jobs_status_check;
alter table public.transcription_jobs
    add constraint transcription_jobs_status_check
    check (status in (
        'upload_pending', 'queued', 'processing', 'succeeded', 'failed', 'cancelled'
    ));

alter table public.transcription_jobs
    add column if not exists meeting_id uuid,
    add column if not exists transcript_id uuid,
    add column if not exists uploaded_at timestamptz;

-- Private bucket. Clients receive short-lived signed upload URLs; no public
-- bucket and no broad Storage object policy are created.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'meeting-audio',
    'meeting-audio',
    false,
    524288000,
    array[
        'audio/mpeg', 'audio/mp4', 'audio/m4a', 'audio/x-m4a', 'audio/wav',
        'audio/x-wav', 'audio/webm', 'audio/ogg', 'audio/flac',
        'audio/aac', 'audio/3gpp'
    ]
)
on conflict (id) do update
set public = false,
    file_size_limit = excluded.file_size_limit,
    allowed_mime_types = excluded.allowed_mime_types;

-- Atomic, lease-checked completion: transcript and meeting rows are committed
-- in the same transaction as the succeeded job state.
create or replace function public.complete_transcription_job(
    p_job_id uuid,
    p_worker_id text,
    p_provider_id text,
    p_result jsonb
)
returns setof public.transcription_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_job public.transcription_jobs%rowtype;
    v_meeting_id uuid;
    v_transcript_id uuid;
begin
    select * into v_job
      from public.transcription_jobs
     where id = p_job_id
       and status = 'processing'
       and locked_by = p_worker_id
       and locked_until > now()
     for update;

    if not found then
        return;
    end if;

    insert into public.meetings (owner_id, title, source)
    values (
        v_job.owner_id,
        coalesce(nullif(v_job.filename, ''), 'Untitled meeting'),
        case when v_job.source = 'android_upload' then 'android' else 'web' end
    )
    returning id into v_meeting_id;

    insert into public.transcripts (
        meeting_id, owner_id, content, language, model, source, is_final
    )
    values (
        v_meeting_id,
        v_job.owner_id,
        coalesce(p_result->>'text', ''),
        p_result->>'language',
        p_result->>'model',
        'server_inference',
        true
    )
    returning id into v_transcript_id;

    return query
    update public.transcription_jobs
       set status = 'succeeded',
           provider_id = p_provider_id,
           result = p_result,
           meeting_id = v_meeting_id,
           transcript_id = v_transcript_id,
           updated_at = now(),
           completed_at = now(),
           locked_by = null,
           locked_until = null
     where id = p_job_id
    returning *;
end;
$$;

revoke all on function public.complete_transcription_job(uuid, text, text, jsonb)
    from public, anon, authenticated;
grant execute on function public.complete_transcription_job(uuid, text, text, jsonb)
    to service_role;

-- Idempotent sync endpoint for phone-side offline transcripts.
create or replace function public.sync_offline_meeting(
    p_owner_id uuid,
    p_client_event_id uuid,
    p_device_id text,
    p_title text,
    p_started_at timestamptz,
    p_ended_at timestamptz,
    p_transcript text,
    p_language text,
    p_model text
)
returns table(meeting_id uuid, transcript_id uuid, replayed boolean)
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_meeting_id uuid;
    v_transcript_id uuid;
    v_existing jsonb;
begin
    if p_owner_id is null or p_client_event_id is null then
        raise exception 'Owner and client event identifiers are required';
    end if;
    if p_device_id is null or char_length(p_device_id) not between 1 and 200 then
        raise exception 'Invalid device identifier';
    end if;
    if p_transcript is null or char_length(p_transcript) = 0 then
        raise exception 'Transcript content is required';
    end if;

    select payload into v_existing
      from public.device_sync_events
     where owner_id = p_owner_id and client_event_id = p_client_event_id;

    if found then
        return query select
            (v_existing->>'meeting_id')::uuid,
            (v_existing->>'transcript_id')::uuid,
            true;
        return;
    end if;

    insert into public.meetings (
        owner_id, title, source, started_at, ended_at
    ) values (
        p_owner_id, coalesce(nullif(p_title, ''), 'Untitled meeting'),
        'android', p_started_at, p_ended_at
    ) returning id into v_meeting_id;

    insert into public.transcripts (
        meeting_id, owner_id, content, language, model, source, is_final
    ) values (
        v_meeting_id, p_owner_id, p_transcript, p_language, p_model,
        'android_offline', true
    ) returning id into v_transcript_id;

    insert into public.device_sync_events (
        owner_id, device_id, client_event_id, event_type, payload
    ) values (
        p_owner_id, p_device_id, p_client_event_id, 'offline_transcript_sync',
        jsonb_build_object('meeting_id', v_meeting_id, 'transcript_id', v_transcript_id)
    )
    on conflict (owner_id, client_event_id) do nothing;

    if not found then
        select payload into v_existing
          from public.device_sync_events
         where owner_id = p_owner_id and client_event_id = p_client_event_id;
        delete from public.transcripts where id = v_transcript_id;
        delete from public.meetings where id = v_meeting_id;
        return query select
            (v_existing->>'meeting_id')::uuid,
            (v_existing->>'transcript_id')::uuid,
            true;
        return;
    end if;

    return query select v_meeting_id, v_transcript_id, false;
end;
$$;

revoke all on function public.sync_offline_meeting(
    uuid, uuid, text, text, timestamptz, timestamptz, text, text, text
) from public, anon, authenticated;
grant execute on function public.sync_offline_meeting(
    uuid, uuid, text, text, timestamptz, timestamptz, text, text, text
) to service_role;

grant select, insert, update, delete on public.meetings to service_role;
grant select, insert, update, delete on public.transcripts to service_role;
grant select, insert, update, delete on public.device_sync_events to service_role;
grant select, insert, update, delete on public.transcription_jobs to service_role;
