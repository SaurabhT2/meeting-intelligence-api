-- Phase 6 completion (P6-03, P6-04, P6-08).
--
-- P6-03 Venue identification: a user-curated venue library. Venues are created from the user's own
--   snapshots and stored at approximate precision only. Matching is proximity to the user's own
--   venues; no third-party geocoder is involved and nothing is applied without user confirmation.
-- P6-08 Conference / offsite mode: a named multi-day event that groups meetings.
-- P6-04 needs no new table: the map view is derived from existing consented snapshots.
--
-- These tables are written only by the API (service role). Authenticated users may read their own
-- rows; they cannot write directly, so every change passes through API validation and consent checks.

create table public.meeting_location_venues (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  name text not null,
  latitude double precision not null,
  longitude double precision not null,
  radius_meters integer not null default 250,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint meeting_location_venues_id_owner_unique unique (id, owner_id),
  constraint meeting_location_venues_name_check check (char_length(btrim(name)) between 1 and 200),
  constraint meeting_location_venues_latitude_check check (latitude between -90 and 90),
  constraint meeting_location_venues_longitude_check check (longitude between -180 and 180),
  constraint meeting_location_venues_radius_check check (radius_meters between 50 and 1000),
  -- Venue coordinates are always stored at approximate precision (3 decimal places, about 110 m).
  constraint meeting_location_venues_rounded_check check (
    latitude = round(latitude::numeric, 3)::double precision
    and longitude = round(longitude::numeric, 3)::double precision
  )
);

create unique index meeting_location_venues_owner_name_idx
  on public.meeting_location_venues (owner_id, lower(btrim(name)));

create table public.meeting_location_events (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  name text not null,
  kind text not null,
  starts_on date not null,
  ends_on date not null,
  timezone text not null default 'UTC',
  venue_label text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint meeting_location_events_id_owner_unique unique (id, owner_id),
  constraint meeting_location_events_name_check check (char_length(btrim(name)) between 1 and 200),
  constraint meeting_location_events_kind_check check (kind in ('conference', 'offsite')),
  constraint meeting_location_events_dates_check check (ends_on >= starts_on and ends_on - starts_on <= 30),
  constraint meeting_location_events_timezone_check check (char_length(timezone) between 1 and 64),
  constraint meeting_location_events_venue_label_check check (venue_label is null or char_length(venue_label) <= 500)
);

create index meeting_location_events_owner_starts_idx
  on public.meeting_location_events (owner_id, starts_on desc);

-- A meeting belongs to at most one event. Both foreign keys carry owner_id so an event can never
-- contain another user's meeting.
create table public.meeting_location_event_meetings (
  event_id uuid not null,
  meeting_id uuid not null,
  owner_id uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (event_id, meeting_id),
  constraint meeting_location_event_meetings_event_fk foreign key (event_id, owner_id)
    references public.meeting_location_events(id, owner_id) on delete cascade,
  constraint meeting_location_event_meetings_meeting_fk foreign key (meeting_id, owner_id)
    references public.meetings(id, owner_id) on delete cascade,
  constraint meeting_location_event_meetings_one_event unique (meeting_id, owner_id)
);

create index meeting_location_event_meetings_owner_event_idx
  on public.meeting_location_event_meetings (owner_id, event_id);
create index meeting_location_event_meetings_event_owner_idx
  on public.meeting_location_event_meetings (event_id, owner_id);

alter table public.meeting_location_venues enable row level security;
alter table public.meeting_location_events enable row level security;
alter table public.meeting_location_event_meetings enable row level security;

create policy "Owners read their location venues" on public.meeting_location_venues
  for select to authenticated using (owner_id = (select auth.uid()));
create policy "Owners read their location events" on public.meeting_location_events
  for select to authenticated using (owner_id = (select auth.uid()));
create policy "Owners read their location event meetings" on public.meeting_location_event_meetings
  for select to authenticated using (owner_id = (select auth.uid()));

grant select, insert, update, delete on public.meeting_location_venues to service_role;
grant select, insert, update, delete on public.meeting_location_events to service_role;
grant select, insert, update, delete on public.meeting_location_event_meetings to service_role;
grant select on public.meeting_location_venues to authenticated;
grant select on public.meeting_location_events to authenticated;
grant select on public.meeting_location_event_meetings to authenticated;
