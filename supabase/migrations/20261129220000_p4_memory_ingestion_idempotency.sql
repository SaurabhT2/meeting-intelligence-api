-- Phase 4: make structured meeting-memory ingestion retry-safe.
-- Existing rows remain valid; source_key is populated for new ingestion writes.

alter table public.memory_observations
    add column if not exists source_key text;

create unique index if not exists memory_observations_owner_source_key_idx
    on public.memory_observations(owner_id, source_key)
    where source_key is not null;
