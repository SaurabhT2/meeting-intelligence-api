-- Phase 4: durable status and safe retry tracking for memory ingestion.
create table if not exists public.memory_ingestion_runs (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    artifact_id uuid not null references public.meeting_artifacts(id) on delete cascade,
    transcript_id uuid,
    occurred_at timestamptz,
    generated_by text,
    status text not null default 'processing'
        check (status in ('processing', 'succeeded', 'failed')),
    attempt_count integer not null default 0 check (attempt_count >= 0),
    observations_considered integer not null default 0,
    observations_inserted integer not null default 0,
    decisions_considered integer not null default 0,
    decisions_inserted integer not null default 0,
    timeline_rows integer not null default 0,
    error_code text,
    started_at timestamptz,
    completed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint memory_ingestion_runs_meeting_owner_fk
        foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    constraint memory_ingestion_runs_owner_artifact_unique
        unique (owner_id, artifact_id)
);

create index if not exists memory_ingestion_runs_owner_status_idx
    on public.memory_ingestion_runs(owner_id, status, updated_at desc);

alter table public.memory_ingestion_runs enable row level security;
create policy "Owners read their memory ingestion runs"
    on public.memory_ingestion_runs
    for select to authenticated using ((select auth.uid()) = owner_id);
revoke all on public.memory_ingestion_runs from public, anon;
grant select on public.memory_ingestion_runs to authenticated;
grant select, insert, update, delete on public.memory_ingestion_runs to service_role;

create or replace function public.start_memory_ingestion(
    p_owner_id uuid,
    p_meeting_id uuid,
    p_artifact_id uuid,
    p_transcript_id uuid,
    p_occurred_at timestamptz,
    p_generated_by text
) returns uuid
language plpgsql security definer set search_path = public
as $$
declare v_run_id uuid;
begin
    insert into public.memory_ingestion_runs (
        owner_id, meeting_id, artifact_id, transcript_id, occurred_at,
        generated_by, status, attempt_count, error_code, started_at,
        completed_at, updated_at
    ) values (
        p_owner_id, p_meeting_id, p_artifact_id, p_transcript_id, p_occurred_at,
        p_generated_by, 'processing', 1, null, now(), null, now()
    )
    on conflict (owner_id, artifact_id) do update set
        meeting_id = excluded.meeting_id,
        transcript_id = excluded.transcript_id,
        occurred_at = excluded.occurred_at,
        generated_by = excluded.generated_by,
        status = 'processing',
        attempt_count = public.memory_ingestion_runs.attempt_count + 1,
        error_code = null,
        started_at = now(),
        completed_at = null,
        updated_at = now()
    returning id into v_run_id;
    return v_run_id;
end;
$$;

create or replace function public.finish_memory_ingestion(
    p_owner_id uuid,
    p_run_id uuid,
    p_status text,
    p_observations_considered integer,
    p_observations_inserted integer,
    p_decisions_considered integer,
    p_decisions_inserted integer,
    p_timeline_rows integer,
    p_error_code text default null
) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare v_run public.memory_ingestion_runs;
begin
    if p_status not in ('succeeded', 'failed') then
        raise exception 'Invalid memory ingestion terminal status' using errcode = '22023';
    end if;
    update public.memory_ingestion_runs set
        status = p_status,
        observations_considered = greatest(coalesce(p_observations_considered, 0), 0),
        observations_inserted = greatest(coalesce(p_observations_inserted, 0), 0),
        decisions_considered = greatest(coalesce(p_decisions_considered, 0), 0),
        decisions_inserted = greatest(coalesce(p_decisions_inserted, 0), 0),
        timeline_rows = greatest(coalesce(p_timeline_rows, 0), 0),
        error_code = left(p_error_code, 2000),
        completed_at = now(),
        updated_at = now()
    where id = p_run_id and owner_id = p_owner_id
    returning * into v_run;
    if not found then return null; end if;
    return to_jsonb(v_run);
end;
$$;

revoke all on function public.start_memory_ingestion(uuid,uuid,uuid,uuid,timestamptz,text)
    from public, anon, authenticated;
revoke all on function public.finish_memory_ingestion(uuid,uuid,text,integer,integer,integer,integer,integer,text)
    from public, anon, authenticated;
grant execute on function public.start_memory_ingestion(uuid,uuid,uuid,uuid,timestamptz,text)
    to service_role;
grant execute on function public.finish_memory_ingestion(uuid,uuid,text,integer,integer,integer,integer,integer,text)
    to service_role;
