-- P2-10: durable, owner-scoped speaker display-name corrections.
-- Provider speaker IDs, transcript segments and original labels remain immutable.
-- This additive migration is validated in CI/local Supabase only; it is not
-- applied to the hosted project by this change.

create table if not exists public.meeting_speaker_labels (
    meeting_id uuid not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    speaker_id text not null check (char_length(btrim(speaker_id)) between 1 and 120),
    display_name text not null check (char_length(btrim(display_name)) between 1 and 60),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (meeting_id, owner_id, speaker_id),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);

create index if not exists meeting_speaker_labels_owner_meeting_idx
    on public.meeting_speaker_labels(owner_id, meeting_id);

alter table public.meeting_speaker_labels enable row level security;

create policy "Owners manage their meeting speaker labels"
    on public.meeting_speaker_labels for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

revoke all on table public.meeting_speaker_labels from public, anon;
grant select, insert, update, delete on table public.meeting_speaker_labels to authenticated, service_role;
