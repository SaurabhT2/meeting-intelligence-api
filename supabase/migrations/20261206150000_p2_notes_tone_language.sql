-- P2-29: persist tone and output language for every notes-generation job.
-- Additive local/non-production migration; do not apply to production without approval.

alter table public.meeting_notes_jobs
    add column if not exists tone text not null default 'professional'
        check (tone in ('professional', 'concise', 'warm', 'executive')),
    add column if not exists output_language text not null default 'auto'
        check (output_language in ('auto', 'en', 'hi', 'zh', 'ja', 'ko'));

-- A user may generate the same template in different tones/languages. Keep one
-- active job per exact generation profile rather than conflating those requests.
drop index if exists public.meeting_notes_jobs_one_active_per_template;
create unique index if not exists meeting_notes_jobs_one_active_per_profile
    on public.meeting_notes_jobs (
        owner_id,
        meeting_id,
        coalesce(template_id, '00000000-0000-0000-0000-000000000000'::uuid),
        tone,
        output_language
    )
    where status in ('queued', 'processing');

-- Replace the four-argument RPC with an options-aware version. Trailing defaults
-- preserve compatibility for callers that send only the original arguments.
drop function if exists public.enqueue_meeting_notes_job(uuid, uuid, text, uuid);

create or replace function public.enqueue_meeting_notes_job(
    p_owner_id uuid,
    p_meeting_id uuid,
    p_requested_model text default null,
    p_template_id uuid default null,
    p_tone text default 'professional',
    p_output_language text default 'auto'
)
returns setof public.meeting_notes_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_job public.meeting_notes_jobs%rowtype;
begin
    if p_owner_id is null or p_meeting_id is null then
        raise exception 'Owner and meeting identifiers are required';
    end if;

    if p_tone not in ('professional', 'concise', 'warm', 'executive') then
        raise exception 'Unsupported meeting-notes tone';
    end if;
    if p_output_language not in ('auto', 'en', 'hi', 'zh', 'ja', 'ko') then
        raise exception 'Unsupported meeting-notes output language';
    end if;

    if p_template_id is not null and not exists (
        select 1 from public.notes_templates t
         where t.id = p_template_id
           and (t.owner_id is null or t.owner_id = p_owner_id)
    ) then
        raise exception 'Template not found or not owned by user' using errcode = '42501';
    end if;

    select * into v_job
      from public.meeting_notes_jobs
     where owner_id = p_owner_id
       and meeting_id = p_meeting_id
       and coalesce(template_id, '00000000-0000-0000-0000-000000000000'::uuid)
           = coalesce(p_template_id, '00000000-0000-0000-0000-000000000000'::uuid)
       and tone = p_tone
       and output_language = p_output_language
       and status in ('queued', 'processing')
     order by created_at desc
     limit 1;
    if found then
        return next v_job;
        return;
    end if;

    insert into public.meeting_notes_jobs (
        owner_id, meeting_id, requested_model, template_id, tone, output_language
    )
    values (
        p_owner_id, p_meeting_id, nullif(p_requested_model, ''),
        p_template_id, p_tone, p_output_language
    )
    returning * into v_job;

    return next v_job;
exception when unique_violation then
    select * into v_job
      from public.meeting_notes_jobs
     where owner_id = p_owner_id
       and meeting_id = p_meeting_id
       and coalesce(template_id, '00000000-0000-0000-0000-000000000000'::uuid)
           = coalesce(p_template_id, '00000000-0000-0000-0000-000000000000'::uuid)
       and tone = p_tone
       and output_language = p_output_language
       and status in ('queued', 'processing')
     order by created_at desc
     limit 1;
    if found then
        return next v_job;
        return;
    end if;
    raise;
end;
$$;

revoke all on function public.enqueue_meeting_notes_job(uuid, uuid, text, uuid, text, text)
    from public, anon, authenticated;
grant execute on function public.enqueue_meeting_notes_job(uuid, uuid, text, uuid, text, text)
    to service_role;

notify pgrst, 'reload schema';
