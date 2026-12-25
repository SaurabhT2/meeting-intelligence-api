-- P2-31: owner-configurable retention windows.
-- Defaults are 90 days for recordings, transcripts and semantic embeddings.
-- Cleanup is deliberately NOT scheduled by this migration; storage-aware worker
-- acceptance must be in place before any automatic deletion is enabled.

create table if not exists public.privacy_retention_preferences (
    owner_id uuid primary key references auth.users(id) on delete cascade,
    audio_retention_days integer not null default 90
        check (audio_retention_days between 1 and 365),
    transcript_retention_days integer not null default 90
        check (transcript_retention_days between 1 and 365),
    embedding_retention_days integer not null default 90
        check (embedding_retention_days between 1 and 365),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

alter table public.privacy_retention_preferences enable row level security;

create policy "Owners manage their privacy retention preferences"
    on public.privacy_retention_preferences for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

revoke all on table public.privacy_retention_preferences from public, anon;
grant select, insert, update, delete
    on table public.privacy_retention_preferences to authenticated, service_role;
