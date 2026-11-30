-- P0-07: observable local GPU worker liveness.
-- The table is server-managed; no client role may read or mutate worker records.
create table if not exists public.worker_heartbeats (
    worker_id text primary key
        check (char_length(worker_id) between 1 and 128),
    worker_type text not null default 'local_gpu'
        check (worker_type in ('local_gpu')),
    status text not null
        check (status in ('online', 'offline')),
    last_seen_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists worker_heartbeats_last_seen_idx
    on public.worker_heartbeats (last_seen_at desc);

alter table public.worker_heartbeats enable row level security;
revoke all on table public.worker_heartbeats from public, anon, authenticated;
grant select, insert, update, delete on table public.worker_heartbeats to service_role;
