-- Additional Phase 6 integrity guards.
-- Manual snapshots must have a venue label when coordinates are absent.
-- Account/project association type must match an entity owned by the same user.

alter table public.meeting_location_snapshots
  drop constraint if exists meeting_location_snapshots_source_coordinates;
alter table public.meeting_location_snapshots
  add constraint meeting_location_snapshots_source_payload check (
    (source = 'device_location' and latitude is not null and longitude is not null)
    or (source = 'manual' and (
      (latitude is not null and longitude is not null)
      or coalesce(btrim(venue_label), '') <> ''
    ))
  );

create or replace function public.enforce_meeting_location_entity_type()
returns trigger
language plpgsql
security invoker
set search_path = public
as $$
declare
  actual_entity_type text;
begin
  select entity_type into actual_entity_type
  from public.memory_entities
  where id = new.entity_id and owner_id = new.owner_id;

  if actual_entity_type is null or actual_entity_type <> new.association_type then
    raise exception 'Location association must target an owned account or project entity of the matching type'
      using errcode = '42501';
  end if;
  return new;
end;
$$;

create trigger meeting_location_entity_type_guard
  before insert or update on public.meeting_location_entity_links
  for each row execute function public.enforce_meeting_location_entity_type();

revoke all on function public.enforce_meeting_location_entity_type() from public, anon, authenticated;
