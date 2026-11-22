-- W0.7/W0.8: structured meeting notes artifacts and persisted speaker attribution.
-- Apply only to the dedicated Whisper Supabase project after review.

alter table public.transcripts
    add column if not exists segments jsonb not null default '[]'::jsonb,
    add column if not exists speakers jsonb not null default '[]'::jsonb,
    add column if not exists diarization_provider text,
    add column if not exists diarization_model text;

grant select, insert, update, delete on public.meeting_artifacts to service_role;

-- Replace W0.5/W0.6 completion RPC with an extended atomic version that also
-- persists timestamped segments and optional speaker attribution.
drop function if exists public.complete_transcription_job(uuid, text, text, jsonb);

create or replace function public.complete_transcription_job(
    p_job_id uuid,
    p_worker_id text,
    p_provider_id text,
    p_result jsonb,
    p_segments jsonb default '[]'::jsonb,
    p_speakers jsonb default '[]'::jsonb,
    p_diarization_provider text default null,
    p_diarization_model text default null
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
        meeting_id, owner_id, content, language, model, source, is_final,
        segments, speakers, diarization_provider, diarization_model
    )
    values (
        v_meeting_id,
        v_job.owner_id,
        coalesce(p_result->>'text', ''),
        p_result->>'language',
        p_result->>'model',
        'server_inference',
        true,
        coalesce(p_segments, '[]'::jsonb),
        coalesce(p_speakers, '[]'::jsonb),
        p_diarization_provider,
        p_diarization_model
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

revoke all on function public.complete_transcription_job(
    uuid, text, text, jsonb, jsonb, jsonb, text, text
) from public, anon, authenticated;
grant execute on function public.complete_transcription_job(
    uuid, text, text, jsonb, jsonb, jsonb, text, text
) to service_role;
