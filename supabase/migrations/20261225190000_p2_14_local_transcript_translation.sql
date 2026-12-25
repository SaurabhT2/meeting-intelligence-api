-- P2-14: local-only transcript translation, separately persisted and owner scoped.
-- Inference jobs are linked to the source transcript so retention/deletion cascades
-- remove queued/processing translation payloads rather than leaving copied transcript text.

alter table public.local_inference_jobs
    add column if not exists source_transcript_id uuid;

alter table public.local_inference_jobs
    drop constraint if exists local_inference_jobs_source_transcript_owner_fk;

alter table public.local_inference_jobs
    add constraint local_inference_jobs_source_transcript_owner_fk
    foreign key (source_transcript_id, owner_id)
    references public.transcripts (id, owner_id)
    on delete cascade;

create index if not exists local_inference_jobs_source_transcript_idx
    on public.local_inference_jobs (source_transcript_id)
    where source_transcript_id is not null;

-- Replace the owner-scoped enqueue RPC with an optional transcript provenance link.
drop function if exists public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer
);

create or replace function public.enqueue_local_inference_job(
    p_provider text,
    p_operation text,
    p_request jsonb,
    p_idempotency_key text,
    p_owner_id uuid,
    p_max_attempts integer default 3,
    p_required_capabilities jsonb default '{}'::jsonb,
    p_priority integer default 100,
    p_source_transcript_id uuid default null
)
returns setof public.local_inference_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_provider <> 'ollama'
       or p_operation not in ('chat_completions', 'embeddings')
       or p_request is null
       or jsonb_typeof(p_request) <> 'object'
       or nullif(trim(p_idempotency_key), '') is null
       or p_owner_id is null
       or p_max_attempts not between 1 and 10
       or p_required_capabilities is null
       or jsonb_typeof(p_required_capabilities) <> 'object'
       or p_priority not between 0 and 1000 then
        raise exception 'Invalid local inference request';
    end if;

    return query
    insert into public.local_inference_jobs (
        owner_id,
        provider,
        operation,
        request,
        idempotency_key,
        max_attempts,
        required_capabilities,
        priority,
        source_transcript_id
    )
    values (
        p_owner_id,
        p_provider,
        p_operation,
        p_request,
        p_idempotency_key,
        p_max_attempts,
        p_required_capabilities,
        p_priority,
        p_source_transcript_id
    )
    on conflict (idempotency_key)
    do update set idempotency_key = excluded.idempotency_key
    returning *;
end;
$$;

revoke all on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer, uuid
) from public, anon, authenticated;
grant execute on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer, uuid
) to service_role;

create table if not exists public.transcript_translations (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    transcript_id uuid not null,
    source_language text not null default 'auto' check (char_length(source_language) between 2 and 32),
    target_language text not null check (char_length(target_language) between 2 and 5),
    model text not null check (char_length(model) between 1 and 100),
    status text not null default 'queued'
        check (status in ('queued', 'processing', 'succeeded', 'failed')),
    idempotency_key text not null,
    source_fingerprint text not null check (source_fingerprint ~ '^[0-9a-f]{64}$'),
    local_inference_job_ids uuid[] not null default '{}'::uuid[],
    translated_text text,
    translated_segments jsonb not null default '[]'::jsonb
        check (jsonb_typeof(translated_segments) = 'array'),
    error_code text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (meeting_id, owner_id)
        references public.meetings (id, owner_id) on delete cascade,
    foreign key (transcript_id, owner_id)
        references public.transcripts (id, owner_id) on delete cascade,
    unique (owner_id, idempotency_key),
    check (
        (status = 'succeeded' and translated_text is not null and error_code is null)
        or status <> 'succeeded'
    )
);

create index if not exists transcript_translations_owner_meeting_created_idx
    on public.transcript_translations (owner_id, meeting_id, created_at desc);
create index if not exists transcript_translations_source_idx
    on public.transcript_translations (transcript_id, owner_id);

alter table public.transcript_translations enable row level security;
revoke all privileges on public.transcript_translations from public, anon, authenticated;
grant select on public.transcript_translations to authenticated;
grant select, insert, update, delete on public.transcript_translations to service_role;

drop policy if exists "Owners read their transcript translations"
    on public.transcript_translations;
create policy "Owners read their transcript translations"
    on public.transcript_translations for select to authenticated
    using ((select auth.uid()) = owner_id);

notify pgrst, 'reload schema';
