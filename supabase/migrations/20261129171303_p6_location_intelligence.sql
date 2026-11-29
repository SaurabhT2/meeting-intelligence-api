-- Phase 6 (V2.3): contextual and location intelligence.
-- Location data is independent of meeting content and cascades only when its source meeting is deleted.
-- Exact coordinates require both global and per-meeting opt-in. Approximate coordinates are rounded to 3 decimals.

create table public.meeting_location_preferences (
  owner_id uuid primary key references auth.users(id) on delete cascade,
  enabled boolean not null default false,
  allow_exact boolean not null default false,
  consent_version text not null default 'phase6-v1',
  updated_at timestamptz not null default now(),
  constraint meeting_location_preferences_exact_requires_enabled check (allow_exact = false or enabled = true)
);

create table public.meeting_location_consents (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  meeting_id uuid not null,
  enabled boolean not null default false,
  allow_exact boolean not null default false,
  consent_version text not null default 'phase6-v1',
  consented_at timestamptz,
  revoked_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint meeting_location_consents_meeting_owner_fk foreign key (meeting_id, owner_id)
    references public.meetings(id, owner_id) on delete cascade,
  constraint meeting_location_consents_unique_meeting unique (meeting_id, owner_id),
  constraint meeting_location_consents_exact_requires_enabled check (allow_exact = false or enabled = true),
  constraint meeting_location_consents_enabled_timestamp check (
    (enabled = true and consented_at is not null and revoked_at is null)
    or (enabled = false and revoked_at is not null)
  )
);

create table public.meeting_location_snapshots (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  meeting_id uuid not null,
  boundary text not null check (boundary in ('start', 'end')),
  precision_level text not null default 'approximate' check (precision_level in ('approximate', 'exact')),
  latitude double precision,
  longitude double precision,
  venue_label text check (venue_label is null or char_length(venue_label) <= 500),
  captured_at timestamptz not null default now(),
  source text not null check (source in ('device_location', 'manual')),
  consent_version text not null default 'phase6-v1',
  idempotency_key uuid not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint meeting_location_snapshots_meeting_owner_fk foreign key (meeting_id, owner_id)
    references public.meetings(id, owner_id) on delete cascade,
  constraint meeting_location_snapshots_coordinates_pair check (
    (latitude is null and longitude is null) or (latitude is not null and longitude is not null)
  ),
  constraint meeting_location_snapshots_latitude_range check (latitude is null or latitude between -90 and 90),
  constraint meeting_location_snapshots_longitude_range check (longitude is null or longitude between -180 and 180),
  constraint meeting_location_snapshots_source_coordinates check (source = 'manual' or latitude is not null),
  constraint meeting_location_snapshots_approximate_rounding check (
    precision_level <> 'approximate' or latitude is null
    or (latitude = round(latitude::numeric, 3)::double precision
      and longitude = round(longitude::numeric, 3)::double precision)
  ),
  constraint meeting_location_snapshots_boundary_unique unique (meeting_id, owner_id, boundary),
  constraint meeting_location_snapshots_idempotency_unique unique (owner_id, idempotency_key),
  constraint meeting_location_snapshots_id_owner_unique unique (id, owner_id)
);

create table public.meeting_location_entity_links (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  snapshot_id uuid not null,
  entity_id uuid not null,
  association_type text not null check (association_type in ('account', 'project')),
  created_at timestamptz not null default now(),
  constraint meeting_location_entity_links_snapshot_owner_fk foreign key (snapshot_id, owner_id)
    references public.meeting_location_snapshots(id, owner_id) on delete cascade,
  constraint meeting_location_entity_links_entity_owner_fk foreign key (entity_id, owner_id)
    references public.memory_entities(id, owner_id) on delete cascade,
  constraint meeting_location_entity_links_unique unique (snapshot_id, entity_id, association_type)
);

create table public.meeting_location_consent_events (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  meeting_id uuid,
  scope text not null check (scope in ('global', 'meeting')),
  enabled boolean not null,
  allow_exact boolean not null default false,
  consent_version text not null default 'phase6-v1',
  created_at timestamptz not null default now(),
  constraint meeting_location_consent_events_meeting_owner_fk foreign key (meeting_id, owner_id)
    references public.meetings(id, owner_id) on delete cascade,
  constraint meeting_location_consent_events_scope_meeting check (
    (scope = 'global' and meeting_id is null) or (scope = 'meeting' and meeting_id is not null)
  )
);

create index meeting_location_snapshots_owner_captured_idx
  on public.meeting_location_snapshots(owner_id, captured_at desc);
create index meeting_location_snapshots_meeting_idx
  on public.meeting_location_snapshots(meeting_id, owner_id);
create index meeting_location_entity_links_owner_entity_idx
  on public.meeting_location_entity_links(owner_id, entity_id, association_type);
create index meeting_location_consents_owner_enabled_idx
  on public.meeting_location_consents(owner_id, enabled, meeting_id);

alter table public.meeting_location_preferences enable row level security;
alter table public.meeting_location_consents enable row level security;
alter table public.meeting_location_snapshots enable row level security;
alter table public.meeting_location_entity_links enable row level security;
alter table public.meeting_location_consent_events enable row level security;

create policy "Owners manage their location preferences" on public.meeting_location_preferences
  for all to authenticated using ((select auth.uid()) = owner_id)
  with check ((select auth.uid()) = owner_id);
create policy "Owners manage their meeting location consents" on public.meeting_location_consents
  for all to authenticated using ((select auth.uid()) = owner_id)
  with check ((select auth.uid()) = owner_id);
create policy "Owners manage their location snapshots" on public.meeting_location_snapshots
  for all to authenticated using ((select auth.uid()) = owner_id)
  with check ((select auth.uid()) = owner_id);
create policy "Owners manage their location entity links" on public.meeting_location_entity_links
  for all to authenticated using ((select auth.uid()) = owner_id)
  with check ((select auth.uid()) = owner_id);
create policy "Owners read their location consent events" on public.meeting_location_consent_events
  for select to authenticated using ((select auth.uid()) = owner_id);

grant select, insert, update, delete on public.meeting_location_preferences to service_role;
grant select, insert, update, delete on public.meeting_location_consents to service_role;
grant select, insert, update, delete on public.meeting_location_snapshots to service_role;
grant select, insert, update, delete on public.meeting_location_entity_links to service_role;
grant select, insert, delete on public.meeting_location_consent_events to service_role;
grant select on public.meeting_location_preferences to authenticated;
grant select, insert, update, delete on public.meeting_location_consents to authenticated;
grant select, insert, update, delete on public.meeting_location_snapshots to authenticated;
grant select, insert, update, delete on public.meeting_location_entity_links to authenticated;
grant select on public.meeting_location_consent_events to authenticated;

create or replace function public.enforce_meeting_location_snapshot_consent()
returns trigger language plpgsql security invoker set search_path = public as $$
declare global_allowed boolean; exact_global boolean; meeting_allowed boolean; exact_meeting boolean;
begin
  select enabled, allow_exact into global_allowed, exact_global
    from public.meeting_location_preferences where owner_id = new.owner_id;
  select enabled, allow_exact into meeting_allowed, exact_meeting
    from public.meeting_location_consents
    where owner_id = new.owner_id and meeting_id = new.meeting_id and revoked_at is null;
  if coalesce(global_allowed, false) is not true or coalesce(meeting_allowed, false) is not true then
    raise exception 'Location consent is not active for this owner and meeting' using errcode = '42501';
  end if;
  if new.precision_level = 'exact'
     and (coalesce(exact_global, false) is not true or coalesce(exact_meeting, false) is not true) then
    raise exception 'Exact location consent is not active' using errcode = '42501';
  end if;
  return new;
end;
$$;
create trigger meeting_location_snapshot_consent_guard before insert or update
  on public.meeting_location_snapshots for each row
  execute function public.enforce_meeting_location_snapshot_consent();
revoke all on function public.enforce_meeting_location_snapshot_consent() from public, anon, authenticated;

create or replace function public.search_meeting_locations(
  p_owner_id uuid, p_query text default null, p_from timestamptz default null,
  p_to timestamptz default null, p_latitude double precision default null,
  p_longitude double precision default null, p_radius_meters double precision default null,
  p_entity_id uuid default null, p_limit integer default 100
)
returns table (
  id uuid, meeting_id uuid, boundary text, precision_level text, latitude double precision,
  longitude double precision, venue_label text, captured_at timestamptz, source text,
  consent_version text, meeting_title text, meeting_started_at timestamptz,
  meeting_ended_at timestamptz, entity_id uuid, entity_name text,
  association_type text, distance_meters double precision
)
language sql stable security invoker set search_path = public as $$
  select s.id, s.meeting_id, s.boundary, s.precision_level, s.latitude, s.longitude,
    s.venue_label, s.captured_at, s.source, s.consent_version,
    m.title, m.started_at, m.ended_at, e.id, e.canonical_name, l.association_type,
    case when p_latitude is not null and p_longitude is not null
      and s.latitude is not null and s.longitude is not null
      then 6371000 * 2 * asin(sqrt(
        power(sin(radians(s.latitude - p_latitude) / 2), 2)
        + cos(radians(p_latitude)) * cos(radians(s.latitude))
        * power(sin(radians(s.longitude - p_longitude) / 2), 2)))
      else null end
  from public.meeting_location_snapshots s
  join public.meetings m on m.id = s.meeting_id and m.owner_id = s.owner_id
  join public.meeting_location_preferences pref on pref.owner_id = s.owner_id and pref.enabled
  join public.meeting_location_consents c on c.owner_id = s.owner_id and c.meeting_id = s.meeting_id
    and c.enabled and c.revoked_at is null
  left join public.meeting_location_entity_links l on l.owner_id = s.owner_id and l.snapshot_id = s.id
  left join public.memory_entities e on e.owner_id = l.owner_id and e.id = l.entity_id
  where s.owner_id = p_owner_id
    and (p_query is null or btrim(p_query) = '' or coalesce(s.venue_label, '') ilike '%' || p_query || '%'
      or coalesce(m.title, '') ilike '%' || p_query || '%'
      or coalesce(e.canonical_name, '') ilike '%' || p_query || '%')
    and (p_from is null or s.captured_at >= p_from)
    and (p_to is null or s.captured_at <= p_to)
    and (p_entity_id is null or e.id = p_entity_id)
    and (p_radius_meters is null or (
      p_latitude is not null and p_longitude is not null
      and s.latitude is not null and s.longitude is not null
      and 6371000 * 2 * asin(sqrt(
        power(sin(radians(s.latitude - p_latitude) / 2), 2)
        + cos(radians(p_latitude)) * cos(radians(s.latitude))
        * power(sin(radians(s.longitude - p_longitude) / 2), 2))) <= p_radius_meters))
  order by s.captured_at desc
  limit least(greatest(coalesce(p_limit, 100), 1), 500);
$$;
revoke all on function public.search_meeting_locations(uuid, text, timestamptz, timestamptz, double precision, double precision, double precision, uuid, integer) from public, anon, authenticated;
grant execute on function public.search_meeting_locations(uuid, text, timestamptz, timestamptz, double precision, double precision, double precision, uuid, integer) to service_role;
