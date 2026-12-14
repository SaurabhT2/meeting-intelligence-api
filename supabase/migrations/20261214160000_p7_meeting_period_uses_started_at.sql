-- Use the actual meeting start time for calendar-day queries. Fall back to
-- created_at only for legacy/imported meetings without a start timestamp.
create or replace function public.get_owner_meetings_in_period(
    p_owner_id uuid,
    p_start timestamptz,
    p_end timestamptz,
    p_limit integer default 1000
)
returns jsonb
language plpgsql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
declare
    v_result jsonb;
begin
    if p_owner_id is null
       or p_start is null
       or p_end is null
       or p_start >= p_end
       or p_limit not between 1 and 1000 then
        raise exception 'Invalid meeting period query';
    end if;

    select jsonb_build_object(
        'meeting_count',
        (
            select count(*)
              from public.meetings m
             where m.owner_id = p_owner_id
               and coalesce(m.started_at, m.created_at) >= p_start
               and coalesce(m.started_at, m.created_at) < p_end
        ),
        'meetings',
        coalesce(
            (
                select jsonb_agg(
                    jsonb_build_object('id', selected.id, 'title', selected.title)
                    order by selected.meeting_at asc
                )
                  from (
                    select m.id, m.title, coalesce(m.started_at, m.created_at) as meeting_at
                      from public.meetings m
                     where m.owner_id = p_owner_id
                       and coalesce(m.started_at, m.created_at) >= p_start
                       and coalesce(m.started_at, m.created_at) < p_end
                     order by coalesce(m.started_at, m.created_at) asc
                     limit p_limit
                  ) selected
            ),
            '[]'::jsonb
        )
    ) into v_result;

    return v_result;
end;
$$;

revoke all on function public.get_owner_meetings_in_period(uuid, timestamptz, timestamptz, integer)
    from public, anon, authenticated;
grant execute on function public.get_owner_meetings_in_period(uuid, timestamptz, timestamptz, integer)
    to service_role;
