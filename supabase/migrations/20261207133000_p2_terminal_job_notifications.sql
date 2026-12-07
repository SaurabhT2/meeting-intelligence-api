-- P2-27: surface terminal transcription, meeting-notes and assistant-job outcomes in the existing inbox.
-- Notifications are created transactionally with the job status transition. Retry transitions
-- (processing -> queued) deliberately do not notify; only succeeded/failed are terminal here.

create or replace function public.notify_terminal_meeting_job()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_type text;
    v_title text;
    v_body text;
    v_payload jsonb;
begin
    if old.status is not distinct from new.status
       or new.status not in ('succeeded', 'failed') then
        return new;
    end if;

    if tg_table_name = 'meeting_notes_jobs' then
        v_type := case when new.status = 'succeeded'
            then 'meeting_notes.completed' else 'meeting_notes.failed' end;
        v_title := case when new.status = 'succeeded'
            then 'Meeting notes ready' else 'Meeting notes generation failed' end;
        v_body := case when new.status = 'succeeded'
            then 'Your meeting notes are ready to review.'
            else 'Meeting notes could not be generated. You can retry from the meeting.' end;
        v_payload := jsonb_build_object(
            'job_id', new.id,
            'meeting_id', new.meeting_id,
            'status', new.status
        );
    elsif tg_table_name = 'meeting_assistant_jobs' then
        v_type := case when new.status = 'succeeded'
            then 'meeting_assistant.completed' else 'meeting_assistant.failed' end;
        v_title := case when new.status = 'succeeded'
            then 'Meeting answer ready' else 'Meeting assistant request failed' end;
        v_body := case when new.status = 'succeeded'
            then 'Your meeting assistant response is ready.'
            else 'Your meeting assistant request could not be completed. You can retry it.' end;
        v_payload := jsonb_build_object(
            'job_id', new.id,
            'meeting_ids', new.meeting_ids,
            'status', new.status
        );
    elsif tg_table_name = 'transcription_jobs' then
        v_type := case when new.status = 'succeeded'
            then 'transcription.completed' else 'transcription.failed' end;
        v_title := case when new.status = 'succeeded'
            then 'Transcription ready' else 'Transcription failed' end;
        v_body := case when new.status = 'succeeded'
            then 'Your meeting transcription is ready to review.'
            else 'Your meeting transcription could not be completed. You can retry it.' end;
        v_payload := jsonb_build_object(
            'job_id', new.id,
            'source', new.source,
            'status', new.status
        );
    else
        return new;
    end if;

    if new.status = 'failed' and new.error_code is not null then
        v_payload := v_payload || jsonb_build_object('error_code', left(new.error_code, 100));
    end if;

    insert into public.notifications (
        owner_id, notification_type, title, body, payload, dedupe_key
    ) values (
        new.owner_id,
        v_type,
        v_title,
        v_body,
        v_payload,
        tg_table_name || ':' || new.id::text || ':' || new.status
    )
    on conflict (owner_id, dedupe_key) do nothing;

    return new;
end;
$$;

drop trigger if exists meeting_notes_terminal_notification on public.meeting_notes_jobs;
create trigger meeting_notes_terminal_notification
after update of status on public.meeting_notes_jobs
for each row execute function public.notify_terminal_meeting_job();

drop trigger if exists meeting_assistant_terminal_notification on public.meeting_assistant_jobs;
create trigger meeting_assistant_terminal_notification
after update of status on public.meeting_assistant_jobs
for each row execute function public.notify_terminal_meeting_job();

drop trigger if exists transcription_terminal_notification on public.transcription_jobs;
create trigger transcription_terminal_notification
after update of status on public.transcription_jobs
for each row execute function public.notify_terminal_meeting_job();

revoke all on function public.notify_terminal_meeting_job() from public, anon, authenticated;
