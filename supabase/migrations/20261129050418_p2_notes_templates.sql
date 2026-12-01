-- Phase 2: reusable notes templates and multiple independent summaries per meeting.
-- Additive migration; do not apply to production without explicit approval.

create table if not exists public.notes_templates (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid references auth.users(id) on delete cascade,
    name text not null check (char_length(btrim(name)) between 1 and 120),
    description text not null default '',
    prompt text not null check (char_length(btrim(prompt)) between 1 and 12000),
    sections jsonb not null default '[]'::jsonb check (jsonb_typeof(sections) = 'array'),
    is_builtin boolean not null default false,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (not is_builtin or owner_id is null)
);

create unique index if not exists notes_templates_owner_name_idx
    on public.notes_templates(owner_id, lower(name))
    where owner_id is not null;

insert into public.notes_templates (id, owner_id, name, description, prompt, sections, is_builtin)
values
(
 '00000000-0000-0000-0000-000000000001', null, 'General meeting',
 'Balanced summary, key points, decisions, actions and open questions.',
 'Create concise, accurate general meeting notes. Separate confirmed decisions from proposals. Capture only explicit action owners and due dates.',
 '[{"key":"key_points","heading":"Key points"},{"key":"decisions","heading":"Decisions"},{"key":"action_items","heading":"Action items"},{"key":"open_questions","heading":"Open questions"}]'::jsonb, true
),
(
 '00000000-0000-0000-0000-000000000002', null, '1:1',
 'One-to-one conversation with priorities, feedback and follow-ups.',
 'Structure the notes for a one-to-one. Capture wellbeing only when explicitly discussed, progress, feedback, blockers, development topics and agreed follow-ups. Do not infer personal attributes.',
 '[{"key":"progress","heading":"Progress and wins"},{"key":"feedback","heading":"Feedback"},{"key":"blockers","heading":"Blockers"},{"key":"development","heading":"Development topics"},{"key":"actions","heading":"Agreed actions"}]'::jsonb, true
),
(
 '00000000-0000-0000-0000-000000000003', null, 'Sales discovery (BANT)',
 'Customer discovery using budget, authority, need and timeline.',
 'Structure sales discovery using BANT: budget, authority, need and timeline. Mark unknown fields as unknown; never infer budget, buying authority or urgency.',
 '[{"key":"customer_context","heading":"Customer context"},{"key":"need","heading":"Needs and pain points"},{"key":"budget","heading":"Budget"},{"key":"authority","heading":"Authority and stakeholders"},{"key":"timeline","heading":"Timeline"},{"key":"next_steps","heading":"Next steps"}]'::jsonb, true
),
(
 '00000000-0000-0000-0000-000000000004', null, 'Interview debrief',
 'Interview evidence, strengths, concerns and follow-up questions.',
 'Create an interview debrief grounded in what the interviewer and candidate actually said. Separate observed evidence from assessment. Do not infer protected or sensitive traits.',
 '[{"key":"background","heading":"Candidate background"},{"key":"strengths","heading":"Evidence-backed strengths"},{"key":"concerns","heading":"Concerns and gaps"},{"key":"examples","heading":"Examples discussed"},{"key":"follow_up","heading":"Follow-up questions"}]'::jsonb, true
),
(
 '00000000-0000-0000-0000-000000000005', null, 'Project review',
 'Status, milestones, risks, dependencies and decisions.',
 'Create a project review with delivery status, milestones, dependencies, risks, decisions and accountable next steps. Distinguish facts from forecasts.',
 '[{"key":"status","heading":"Overall status"},{"key":"milestones","heading":"Milestones"},{"key":"risks","heading":"Risks and blockers"},{"key":"dependencies","heading":"Dependencies"},{"key":"decisions","heading":"Decisions"},{"key":"actions","heading":"Next actions"}]'::jsonb, true
),
(
 '00000000-0000-0000-0000-000000000006', null, 'Stand-up',
 'Daily progress, planned work and blockers.',
 'Summarize the stand-up by person where attribution is explicit: yesterday, today and blockers. Avoid duplicating the same update.',
 '[{"key":"completed","heading":"Completed"},{"key":"planned","heading":"Planned"},{"key":"blockers","heading":"Blockers"},{"key":"dependencies","heading":"Dependencies"}]'::jsonb, true
),
(
 '00000000-0000-0000-0000-000000000007', null, 'Lecture and study notes',
 'Concepts, explanations, examples and questions.',
 'Create structured study notes. Preserve technical terms and examples. Separate concepts stated by the speaker from questions raised by attendees.',
 '[{"key":"concepts","heading":"Core concepts"},{"key":"explanations","heading":"Explanations"},{"key":"examples","heading":"Examples"},{"key":"questions","heading":"Questions"},{"key":"revision","heading":"Revision points"}]'::jsonb, true
),
(
 '00000000-0000-0000-0000-000000000008', null, 'SOAP notes',
 'Subjective, objective, assessment and plan sections.',
 'Use the SOAP structure only for information explicitly present in the transcript. Do not invent diagnoses, clinical findings or treatment recommendations. Mark absent information as not discussed.',
 '[{"key":"subjective","heading":"Subjective"},{"key":"objective","heading":"Objective"},{"key":"assessment","heading":"Assessment"},{"key":"plan","heading":"Plan"}]'::jsonb, true
),
(
 '00000000-0000-0000-0000-000000000009', null, 'Leadership review',
 'Executive-level outcomes, decisions, risks and asks.',
 'Create concise leadership notes focused on outcomes, strategic implications, decisions, risks, dependencies and explicit asks. Keep the executive summary short.',
 '[{"key":"outcomes","heading":"Outcomes"},{"key":"decisions","heading":"Decisions"},{"key":"risks","heading":"Risks"},{"key":"asks","heading":"Asks and support required"},{"key":"actions","heading":"Actions"}]'::jsonb, true
)
on conflict (id) do nothing;

alter table public.meeting_notes_jobs
    add column if not exists template_id uuid references public.notes_templates(id) on delete set null;
alter table public.meeting_artifacts
    add column if not exists template_id uuid references public.notes_templates(id) on delete set null;

create index if not exists meeting_artifacts_owner_meeting_template_idx
    on public.meeting_artifacts(owner_id, meeting_id, template_id, created_at desc);

drop index if exists public.meeting_notes_jobs_one_active_per_meeting;
create unique index if not exists meeting_notes_jobs_one_active_per_template
    on public.meeting_notes_jobs (
        owner_id,
        meeting_id,
        coalesce(template_id, '00000000-0000-0000-0000-000000000000'::uuid)
    )
    where status in ('queued', 'processing');

alter table public.notes_templates enable row level security;
revoke all on table public.notes_templates from public, anon;
grant select, insert, update, delete on table public.notes_templates to authenticated, service_role;

create policy "Users read built-in and their own templates"
    on public.notes_templates for select to authenticated
    using (owner_id is null or (select auth.uid()) = owner_id);
create policy "Users create their own templates"
    on public.notes_templates for insert to authenticated
    with check ((select auth.uid()) = owner_id and is_builtin = false);
create policy "Users update their own templates"
    on public.notes_templates for update to authenticated
    using ((select auth.uid()) = owner_id and is_builtin = false)
    with check ((select auth.uid()) = owner_id and is_builtin = false);
create policy "Users delete their own templates"
    on public.notes_templates for delete to authenticated
    using ((select auth.uid()) = owner_id and is_builtin = false);

revoke all on function public.enqueue_meeting_notes_job(uuid, uuid, text) from public, anon, authenticated;
drop function if exists public.enqueue_meeting_notes_job(uuid, uuid, text);

create or replace function public.enqueue_meeting_notes_job(
    p_owner_id uuid,
    p_meeting_id uuid,
    p_requested_model text default null,
    p_template_id uuid default null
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
       and status in ('queued', 'processing')
     order by created_at desc
     limit 1;
    if found then
        return next v_job;
        return;
    end if;

    insert into public.meeting_notes_jobs (owner_id, meeting_id, requested_model, template_id)
    values (p_owner_id, p_meeting_id, nullif(p_requested_model, ''), p_template_id)
    returning * into v_job;

    return next v_job;
exception when unique_violation then
    select * into v_job
      from public.meeting_notes_jobs
     where owner_id = p_owner_id
       and meeting_id = p_meeting_id
       and coalesce(template_id, '00000000-0000-0000-0000-000000000000'::uuid)
           = coalesce(p_template_id, '00000000-0000-0000-0000-000000000000'::uuid)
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

create or replace function public.complete_meeting_notes_job(
    p_job_id uuid,
    p_worker_id text,
    p_notes jsonb,
    p_generated_by text
)
returns setof public.meeting_notes_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_job public.meeting_notes_jobs%rowtype;
    v_artifact_id uuid;
    v_template_name text;
begin
    select * into v_job
      from public.meeting_notes_jobs
     where id = p_job_id
       and status = 'processing'
       and locked_by = p_worker_id
       and locked_until > now()
     for update;
    if not found then
        return;
    end if;

    if v_job.template_id is not null then
        select name into v_template_name
          from public.notes_templates
         where id = v_job.template_id;
    end if;

    insert into public.meeting_artifacts (
        owner_id, meeting_id, artifact_type, content, generated_by, template_id
    ) values (
        v_job.owner_id,
        v_job.meeting_id,
        'custom',
        jsonb_build_object(
            'kind', 'meeting_notes',
            'schema_version', '2.0',
            'template_id', v_job.template_id,
            'template_name', v_template_name,
            'notes', p_notes
        ),
        p_generated_by,
        v_job.template_id
    )
    returning id into v_artifact_id;

    return query
    update public.meeting_notes_jobs
       set status = 'succeeded',
           artifact_id = v_artifact_id,
           generated_by = p_generated_by,
           error_code = null,
           completed_at = now(),
           updated_at = now(),
           locked_by = null,
           locked_until = null
     where id = p_job_id
    returning *;
end;
$$;

revoke all on function public.enqueue_meeting_notes_job(uuid, uuid, text, uuid)
    from public, anon, authenticated;
revoke all on function public.complete_meeting_notes_job(uuid, text, jsonb, text)
    from public, anon, authenticated;
grant execute on function public.enqueue_meeting_notes_job(uuid, uuid, text, uuid) to service_role;
grant execute on function public.complete_meeting_notes_job(uuid, text, jsonb, text) to service_role;
