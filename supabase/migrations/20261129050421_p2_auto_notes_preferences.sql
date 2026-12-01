-- Phase 2: opt-in automatic notes generation after transcription completes.

create table if not exists public.meeting_intelligence_preferences (
    owner_id uuid primary key references auth.users(id) on delete cascade,
    auto_generate_notes boolean not null default false,
    default_template_id uuid references public.notes_templates(id) on delete set null
        default '00000000-0000-0000-0000-000000000001',
    updated_at timestamptz not null default now()
);

alter table public.meeting_intelligence_preferences enable row level security;
revoke all on table public.meeting_intelligence_preferences from public, anon;
grant select, insert, update on table public.meeting_intelligence_preferences to authenticated, service_role;

create policy "Users manage their own meeting intelligence preferences"
    on public.meeting_intelligence_preferences for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
