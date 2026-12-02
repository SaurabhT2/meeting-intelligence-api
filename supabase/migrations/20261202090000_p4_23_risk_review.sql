-- P4-23: owner-scoped review state for cross-meeting risk candidates.
-- Separate additive migration; source commitments/decisions remain unchanged.
-- P4-23: owner-scoped review state for cross-meeting risk candidates.
-- Review records are separate from source commitments/decisions/priorities/observations.
create table if not exists public.memory_risk_reviews (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_key text not null check (char_length(source_key) between 1 and 500),
    risk_type text not null check (risk_type in (
        'overdue_commitment', 'repeated_carry_forward', 'stale_decision',
        'decision_conflict', 'priority_at_risk', 'recurring_risk'
    )),
    state text not null check (state in ('dismissed', 'resolved')),
    note text check (note is null or char_length(note) <= 2000),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (owner_id, source_key)
);
create index if not exists memory_risk_reviews_owner_updated_idx
    on public.memory_risk_reviews(owner_id, updated_at desc);
alter table public.memory_risk_reviews enable row level security;
revoke all on public.memory_risk_reviews from anon, authenticated;
grant select on public.memory_risk_reviews to authenticated;
grant select, insert, update, delete on public.memory_risk_reviews to service_role;
drop policy if exists memory_risk_reviews_owner_read on public.memory_risk_reviews;
create policy memory_risk_reviews_owner_read
    on public.memory_risk_reviews for select to authenticated
    using (owner_id = (select auth.uid()));
