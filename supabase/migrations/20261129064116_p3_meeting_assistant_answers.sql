-- Phase 3: private saved answers and reports from the meeting assistant.
-- Apply to the dedicated test project first; production application requires separate approval.

create table if not exists public.meeting_assistant_answers (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    title text not null default 'Saved answer' check (char_length(title) <= 300),
    question text not null check (char_length(question) between 3 and 4000),
    answer text not null check (char_length(answer) between 1 and 20000),
    source_meeting_ids uuid[] not null default '{}'::uuid[],
    citations jsonb not null default '[]'::jsonb
        check (jsonb_typeof(citations) = 'array'),
    confidence text not null default 'low'
        check (confidence in ('high', 'medium', 'low')),
    prompt_version text,
    created_at timestamptz not null default now(),
    check (cardinality(source_meeting_ids) between 1 and 20)
);

create index if not exists meeting_assistant_answers_owner_created_idx
    on public.meeting_assistant_answers (owner_id, created_at desc);

alter table public.meeting_assistant_answers enable row level security;

drop policy if exists "Owners read their assistant answers"
    on public.meeting_assistant_answers;
create policy "Owners read their assistant answers"
    on public.meeting_assistant_answers
    for select to authenticated
    using ((select auth.uid()) = owner_id);

drop policy if exists "Owners create their assistant answers"
    on public.meeting_assistant_answers;
create policy "Owners create their assistant answers"
    on public.meeting_assistant_answers
    for insert to authenticated
    with check ((select auth.uid()) = owner_id);

drop policy if exists "Owners delete their assistant answers"
    on public.meeting_assistant_answers;
create policy "Owners delete their assistant answers"
    on public.meeting_assistant_answers
    for delete to authenticated
    using ((select auth.uid()) = owner_id);

grant select, insert, delete on public.meeting_assistant_answers
    to authenticated, service_role;

-- Saved answers contain quoted transcript material. Remove any answer that cites
-- a meeting when that meeting is deleted, so derived content does not outlive it.
create or replace function public.delete_assistant_answers_for_meeting()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    delete from public.meeting_assistant_answers
     where owner_id = old.owner_id
       and old.id = any(source_meeting_ids);
    return old;
end;
$$;

drop trigger if exists meetings_delete_assistant_answers on public.meetings;
create trigger meetings_delete_assistant_answers
before delete on public.meetings
for each row execute function public.delete_assistant_answers_for_meeting();
