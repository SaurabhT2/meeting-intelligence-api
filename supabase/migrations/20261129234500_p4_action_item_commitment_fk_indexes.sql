-- Cover remaining foreign keys identified by Supabase Database Advisors.
create index if not exists action_items_closed_by_idx
    on public.action_items(closed_by);
create index if not exists action_item_events_action_item_owner_idx
    on public.action_item_events(action_item_id, owner_id);
create index if not exists action_item_events_actor_idx
    on public.action_item_events(actor_id);
