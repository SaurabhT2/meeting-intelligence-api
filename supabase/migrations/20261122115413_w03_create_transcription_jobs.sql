-- W0.3: durable, owner-scoped transcription job metadata.
-- Audio binaries and worker leases are intentionally outside this migration.
create table if not exists public.transcription_jobs (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    status text not null default 'queued' check (
        status in ('queued', 'processing', 'succeeded', 'failed', 'cancelled')
    ),
    source text not null check (source in ('android_upload', 'web_upload')),
    filename text not null check (char_length(filename) between 1 and 255),
    content_type text not null check (char_length(content_type) between 1 and 100),
    language text check (language is null or char_length(language) <= 32),
    requested_model text check (requested_model is null or char_length(requested_model) <= 100),
    provider_id text,
    idempotency_key text check (
        idempotency_key is null or char_length(idempotency_key) between 1 and 200
    ),
    error_code text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    completed_at timestamptz,
    unique (owner_id, idempotency_key),
    check (completed_at is null or started_at is not null)
);

create index if not exists transcription_jobs_owner_created_idx
    on public.transcription_jobs (owner_id, created_at desc);
create index if not exists transcription_jobs_queue_idx
    on public.transcription_jobs (created_at)
    where status = 'queued';

alter table public.transcription_jobs enable row level security;

create policy "Owners manage their transcription jobs"
    on public.transcription_jobs for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
