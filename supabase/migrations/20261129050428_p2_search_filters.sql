-- Phase 2: enrich global search with tags, folders, participants and structured filters.
drop function if exists public.search_meetings(uuid, text, integer);

create function public.search_meetings(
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
    if auth.uid() is not null and auth.uid() <> p_owner_id then
        raise exception 'Owner mismatch' using errcode = '42501';
    end if;
    v_query := websearch_to_tsquery('simple', p_query);
    if numnode(v_query) = 0 then
        return;
    end if;

    return query
    select
        m.id,
        m.title,
        case
            when to_tsvector('simple', coalesce(m.title, '')) @@ v_query
                then ts_headline('simple', m.title, v_query,
                    'StartSel=<mark>,StopSel=</mark>,MaxWords=18,MinWords=8')
            when to_tsvector('simple', coalesce(t.content, '')) @@ v_query
                then ts_headline('simple', t.content, v_query,
                    'StartSel=<mark>,StopSel=</mark>,MaxWords=18,MinWords=8')
            else ts_headline(
                'simple',
                concat_ws(' ', tag_data.tag_names, folder_data.folder_name, t.speakers::text),
                v_query,
                'StartSel=<mark>,StopSel=</mark>,MaxWords=18,MinWords=8'
            )
        end as snippet,
        ts_rank_cd(
            setweight(to_tsvector('simple', coalesce(m.title, '')), 'A') ||
            setweight(to_tsvector('simple', coalesce(t.content, '')), 'B') ||
            setweight(to_tsvector('simple', coalesce(tag_data.tag_names, '')), 'B') ||
            setweight(to_tsvector('simple', coalesce(folder_data.folder_name, '')), 'C') ||
            setweight(to_tsvector('simple', coalesce(t.speakers::text, '')), 'C'),
            v_query
        ) as rank,
        m.created_at
    from public.meetings m
    join public.transcripts t
      on t.meeting_id = m.id and t.owner_id = m.owner_id
    left join lateral (
        select string_agg(mt.name, ' ') as tag_names
          from public.meeting_tag_assignments mta
          join public.meeting_tags mt
            on mt.id = mta.tag_id and mt.owner_id = mta.owner_id
         where mta.meeting_id = m.id and mta.owner_id = m.owner_id
    ) tag_data on true
    left join lateral (
        select mf.name as folder_name
          from public.meeting_folder_assignments mfa
          join public.meeting_folders mf
            on mf.id = mfa.folder_id and mf.owner_id = mfa.owner_id
         where mfa.meeting_id = m.id and mfa.owner_id = m.owner_id
         limit 1
    ) folder_data on true
    where m.owner_id = p_owner_id
      and (p_from_date is null or m.created_at::date >= p_from_date)
      and (p_to_date is null or m.created_at::date <= p_to_date)
      and (p_meeting_id is null or m.id = p_meeting_id)
      and (
          p_speaker_id is null
          or exists (
              select 1
                from jsonb_array_elements(coalesce(t.speakers, '[]'::jsonb)) speaker
               where coalesce(speaker->>'speaker_id', speaker->>'id', speaker->>'label') = p_speaker_id
                  or speaker->>'display_name' ilike '%' || p_speaker_id || '%'
          )
      )
      and (
          to_tsvector('simple', coalesce(t.content, '')) @@ v_query
          or to_tsvector('simple', coalesce(m.title, '')) @@ v_query
          or to_tsvector('simple', coalesce(tag_data.tag_names, '')) @@ v_query
          or to_tsvector('simple', coalesce(folder_data.folder_name, '')) @@ v_query
          or to_tsvector('simple', coalesce(t.speakers::text, '')) @@ v_query
      )
    order by rank desc, m.created_at desc
    limit greatest(1, least(coalesce(p_limit, 50), 100));
end;
$$;

revoke all on function public.search_meetings(uuid, text, integer, date, date, uuid, text)
    from public, anon;
grant execute on function public.search_meetings(uuid, text, integer, date, date, uuid, text)
    to authenticated, service_role;
