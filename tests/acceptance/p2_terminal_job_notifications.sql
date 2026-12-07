-- P2-27 transactional acceptance for all terminal background-job notifications.
-- Uses synthetic auth identities and rolls every fixture back.
begin;

select set_config('app.test_owner_id', :'owner_id', true);

do $acceptance$
declare
    v_owner uuid := current_setting('app.test_owner_id')::uuid;
    v_meeting uuid;
    v_job uuid;
    v_transcription_retry uuid;
    v_notes_retry uuid;
    v_assistant_retry uuid;
    v_count integer;
    v_payload jsonb;
begin
    if not exists (select 1 from auth.users where id = v_owner) then
        raise exception 'AT-P2-27-000: synthetic owner identity is required';
    end if;

    insert into public.meetings(owner_id, title, source)
    values (v_owner, 'Synthetic P2-27 notification acceptance', 'android')
    returning id into v_meeting;

    -- Transcription success: exactly one owner-scoped inbox item, with metadata only.
    insert into public.transcription_jobs(owner_id, status, source, filename, content_type)
    values (v_owner, 'processing', 'android_upload', 'acceptance.wav', 'audio/wav')
    returning id into v_job;
    update public.transcription_jobs set status = 'succeeded'
     where id = v_job;
    update public.transcription_jobs set status = 'succeeded' where id = v_job;
    select count(*) into v_count
      from public.notifications
     where owner_id = v_owner and dedupe_key = 'transcription_jobs:' || v_job::text || ':succeeded';
    select payload into v_payload from public.notifications
     where owner_id = v_owner and dedupe_key = 'transcription_jobs:' || v_job::text || ':succeeded';
    if v_count <> 1 or v_payload->>'job_id' <> v_job::text
       or v_payload->>'source' <> 'android_upload'
       or v_payload ? 'audio_object_path' or v_payload ? 'transcript' then
        raise exception 'AT-P2-27-001: transcription success notification is missing, duplicated, or contains private content';
    end if;

    -- Transcription failure: terminal failure is notified and carries a bounded error code.
    insert into public.transcription_jobs(owner_id, status, source, filename, content_type)
    values (v_owner, 'processing', 'web_upload', 'failure.wav', 'audio/wav')
    returning id into v_job;
    update public.transcription_jobs
       set status = 'failed', error_code = 'SYNTHETIC_TRANSCRIPTION_FAILURE'
     where id = v_job;
    if not exists (
        select 1 from public.notifications
         where owner_id = v_owner
           and dedupe_key = 'transcription_jobs:' || v_job::text || ':failed'
           and notification_type = 'transcription.failed'
           and payload->>'error_code' = 'SYNTHETIC_TRANSCRIPTION_FAILURE'
    ) then
        raise exception 'AT-P2-27-002: transcription failure notification is missing';
    end if;

    -- Meeting-notes success and failure.
    insert into public.meeting_notes_jobs(owner_id, meeting_id, status)
    values (v_owner, v_meeting, 'processing') returning id into v_job;
    update public.meeting_notes_jobs set status = 'succeeded', completed_at = now() where id = v_job;
    if not exists (
        select 1 from public.notifications
         where owner_id = v_owner
           and dedupe_key = 'meeting_notes_jobs:' || v_job::text || ':succeeded'
           and notification_type = 'meeting_notes.completed'
    ) then
        raise exception 'AT-P2-27-003: meeting-notes success notification is missing';
    end if;

    insert into public.meeting_notes_jobs(owner_id, meeting_id, status, error_code)
    values (v_owner, v_meeting, 'processing', 'SYNTHETIC_NOTES_FAILURE') returning id into v_job;
    update public.meeting_notes_jobs set status = 'failed', completed_at = now() where id = v_job;
    if not exists (
        select 1 from public.notifications
         where owner_id = v_owner
           and dedupe_key = 'meeting_notes_jobs:' || v_job::text || ':failed'
           and notification_type = 'meeting_notes.failed'
           and payload->>'error_code' = 'SYNTHETIC_NOTES_FAILURE'
    ) then
        raise exception 'AT-P2-27-004: meeting-notes failure notification is missing';
    end if;

    -- Meeting-assistant success and failure. The question text must never enter the notification.
    insert into public.meeting_assistant_jobs(owner_id, meeting_ids, question, status)
    values (v_owner, array[v_meeting], 'Synthetic private question for acceptance', 'processing')
    returning id into v_job;
    update public.meeting_assistant_jobs set status = 'succeeded', completed_at = now() where id = v_job;
    select payload into v_payload from public.notifications
     where owner_id = v_owner
       and dedupe_key = 'meeting_assistant_jobs:' || v_job::text || ':succeeded';
    if not found or v_payload ? 'question' then
        raise exception 'AT-P2-27-005: assistant success notification is missing or exposes question content';
    end if;

    insert into public.meeting_assistant_jobs(owner_id, meeting_ids, question, status, error_code)
    values (v_owner, array[v_meeting], 'Another synthetic private question', 'processing', 'SYNTHETIC_ASSISTANT_FAILURE')
    returning id into v_job;
    update public.meeting_assistant_jobs set status = 'failed', completed_at = now() where id = v_job;
    if not exists (
        select 1 from public.notifications
         where owner_id = v_owner
           and dedupe_key = 'meeting_assistant_jobs:' || v_job::text || ':failed'
           and notification_type = 'meeting_assistant.failed'
           and payload->>'error_code' = 'SYNTHETIC_ASSISTANT_FAILURE'
    ) then
        raise exception 'AT-P2-27-006: assistant failure notification is missing';
    end if;

    -- Retryable transitions must remain silent for all three job families.
    insert into public.transcription_jobs(owner_id, status, source, filename, content_type)
    values (v_owner, 'queued', 'android_upload', 'retry.wav', 'audio/wav')
    returning id into v_transcription_retry;
    update public.transcription_jobs set status = 'processing' where id = v_transcription_retry;
    update public.transcription_jobs set status = 'queued' where id = v_transcription_retry;

    insert into public.meeting_notes_jobs(owner_id, meeting_id, status)
    values (v_owner, v_meeting, 'queued') returning id into v_notes_retry;
    update public.meeting_notes_jobs set status = 'processing' where id = v_notes_retry;
    update public.meeting_notes_jobs set status = 'queued' where id = v_notes_retry;

    insert into public.meeting_assistant_jobs(owner_id, meeting_ids, question, status)
    values (v_owner, array[v_meeting], 'Retryable synthetic question', 'queued')
    returning id into v_assistant_retry;
    update public.meeting_assistant_jobs set status = 'processing' where id = v_assistant_retry;
    update public.meeting_assistant_jobs set status = 'queued' where id = v_assistant_retry;

    if exists (
        select 1 from public.notifications
         where owner_id = v_owner
           and dedupe_key in (
               'transcription_jobs:' || v_transcription_retry::text || ':succeeded',
               'transcription_jobs:' || v_transcription_retry::text || ':failed',
               'meeting_notes_jobs:' || v_notes_retry::text || ':succeeded',
               'meeting_notes_jobs:' || v_notes_retry::text || ':failed',
               'meeting_assistant_jobs:' || v_assistant_retry::text || ':succeeded',
               'meeting_assistant_jobs:' || v_assistant_retry::text || ':failed'
           )
    ) then
        raise exception 'AT-P2-27-007: non-terminal retry transition created a notification';
    end if;
end
$acceptance$;

rollback;
