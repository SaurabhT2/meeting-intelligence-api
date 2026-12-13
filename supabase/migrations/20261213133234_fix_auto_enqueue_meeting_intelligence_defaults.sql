create or replace function public.enqueue_default_meeting_intelligence(
    p_owner_id uuid,
    p_meeting_id uuid
)
returns table(notes_job_id uuid, workflow_id uuid)
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_auto_generate boolean;
    v_template_id uuid;
    v_notes_job_id uuid;
    v_workflow_id uuid;
begin
    if p_owner_id is null or p_meeting_id is null then
        raise exception 'Owner and meeting identifiers are required';
    end if;

    select preferences.auto_generate_notes, preferences.default_template_id
      into v_auto_generate, v_template_id
      from public.meeting_intelligence_preferences as preferences
     where preferences.owner_id = p_owner_id;

    if not found then
        v_auto_generate := true;
        v_template_id := '00000000-0000-0000-0000-000000000001'::uuid;
    else
        v_auto_generate := coalesce(v_auto_generate, true);
        v_template_id := coalesce(
            v_template_id,
            '00000000-0000-0000-0000-000000000001'::uuid
        );
    end if;

    if v_auto_generate is false then
        return;
    end if;

    select job.id
      into v_notes_job_id
      from public.enqueue_meeting_notes_job(
          p_owner_id,
          p_meeting_id,
          null,
          v_template_id,
          'professional',
          'auto'
      ) as job
     limit 1;

    if v_notes_job_id is null then
        raise exception 'Automatic meeting-notes job was not enqueued';
    end if;

    select workflow.id
      into v_workflow_id
      from public.enqueue_meeting_intelligence_workflow(v_notes_job_id) as workflow
     limit 1;

    if v_workflow_id is null then
        raise exception 'Automatic meeting-intelligence workflow was not enqueued';
    end if;

    return query select v_notes_job_id, v_workflow_id;
end;
$$;

revoke all on function public.enqueue_default_meeting_intelligence(uuid, uuid)
    from public, anon, authenticated;
grant execute on function public.enqueue_default_meeting_intelligence(uuid, uuid)
    to service_role;
