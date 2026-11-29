-- Phase 2 library foundations: full-text search, bookmarks, human notes and My Actions.
-- This migration is additive. It is intentionally not applied to the production project by this change.

create index if not exists transcripts_content_fts_idx
    on public.transcripts using gin (to_tsvector('simple', coalesce(content, '')));
create index if not exists meetings_title_fts_idx
    on public.meetings using gin (to_tsvector('simple', coalesce(title, '')));

create table if not exists public.meeting_marks (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    start_seconds numeric not null check (start_seconds >= 0),
    kind text not null default 'bookmark' check (kind in ('bookmark', 'highlight')),
    label text,
    note text,
    created_at timestamptz not null default now(),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade
);
create index if not exists meeting_marks_owner_meeting_time_idx
    on public.meeting_marks(owner_id, meeting_id, start_seconds);

create table if not exists public.meeting_human_notes (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    start_seconds numeric,
    body text not null check (char_length(body) between 1 and 10000),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    check (start_seconds is null or start_seconds >= 0)
);
create index if not exists meeting_human_notes_owner_meeting_idx
    on public.meeting_human_notes(owner_id, meeting_id, created_at);

create table if not exists public.action_items (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null,
    text text not null check (char_length(text) between 1 and 4000),
    assignee text,
    due_date date,
    status text not null default 'open' check (status in ('open', 'done', 'dropped')),
    evidence_start_seconds numeric,
    carried_from uuid,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    completed_at timestamptz,
    unique (id, owner_id),
    foreign key (meeting_id, owner_id)
        references public.meetings(id, owner_id) on delete cascade,
    foreign key (carried_from, owner_id)
        references public.action_items(id, owner_id) on delete set null (carried_from),
    check (evidence_start_seconds is null or evidence_start_seconds >= 0)
);
create index if not exists action_items_owner_status_due_idx
    on public.action_items(owner_id, status, due_date, created_at desc);
create index if not exists action_items_meeting_idx
    on public.action_items(owner_id, meeting_id, created_at desc);

alter table public.meeting_marks enable row level security;
alter table public.meeting_human_notes enable row level security;
alter table public.action_items enable row level security;

create policy "Owners manage their meeting marks"
    on public.meeting_marks for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their human notes"
    on public.meeting_human_notes for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);
create policy "Owners manage their action items"
    on public.action_items for all to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

revoke all on table public.meeting_marks from public, anon;
revoke all on table public.meeting_human_notes from public, anon;
revoke all on table public.action_items from public, anon;
grant select, insert, update, delete on table public.meeting_marks to authenticated, service_role;
grant select, insert, update, delete on table public.meeting_human_notes to authenticated, service_role;
grant select, insert, update, delete on table public.action_items to authenticated, service_role;

create or replace function public.search_meetings(
    p_owner_id uuid,
    p_query text,
    p_limit integer default 50,
    p_from_date date default null,
    p_to_date date default null,
    p_meeting_id uuid default null,
    p_speaker_id text default null
)
returns table (
    meeting_id uuid,
    title text,
    snippet text,
    rank real,
    created_at timestamptz
)
language plpgsql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_query tsquery;
begin
    if p_owner_id is null or p_query is null or char_length(btrim(p_query)) < 2 then
        return;
    end if;
    if p_from_date is not null and p_to_date is not null and p_from_date > p_to_date then
        raise exception 'Invalid date range' using errcode = '22023';
    end if;
    if auth.uid() is not null and auth.uid() <> p_owner_id then
        raise exception 'Owner mismatch' using errcode = '42501';
    end if;
    v_query := websearch_to_tsquery('simple', p_query);
    if numnode(v_query) = 0 then
        return;
    end if;
    return query
    select m.id,
           m.title,
           case
               when to_tsvector('simple', coalesce(m.title, '')) @@ v_query
                   then ts_headline(
                       'simple', m.title, v_query,
                       'StartSel=<mark>,StopSel=</mark>,MaxWords=18,MinWords=8'
                   )
               else ts_headline(
                   'simple', t.content, v_query,
                   'StartSel=<mark>,StopSel=</mark>,MaxWords=18,MinWords=8'
               )
           end as snippet,
           ts_rank_cd(
               setweight(to_tsvector('simple', coalesce(m.title, '')), 'A') ||
               setweight(to_tsvector('simple', coalesce(t.content, '')), 'B'),
               v_query
           ) as rank,
           m.created_at
      from public.meetings m
      join public.transcripts t
        on t.meeting_id = m.id and t.owner_id = m.owner_id
     where m.owner_id = p_owner_id
       and (
           p_from_date is null
           or m.created_at >= p_from_date::timestamptz
       )
       and (
           p_to_date is null
           or m.created_at < (p_to_date + 1)::timestamptz
       )
       and (p_meeting_id is null or m.id = p_meeting_id)
       and (
           p_speaker_id is null
           or exists (
               select 1
                 from jsonb_array_elements(coalesce(t.segments, '[]'::jsonb)) segment
                where segment ->> 'speaker_id' = p_speaker_id
           )
       )
       and (
           to_tsvector('simple', coalesce(t.content, '')) @@ v_query
           or to_tsvector('simple', coalesce(m.title, '')) @@ v_query
       )
     order by rank desc, m.created_at desc
     limit greatest(1, least(coalesce(p_limit, 50), 100));
end;
$$;

revoke all on function public.search_meetings(uuid, text, integer, date, date, uuid, text) from public, anon;
grant execute on function public.search_meetings(uuid, text, integer) to authenticated, service_role;
