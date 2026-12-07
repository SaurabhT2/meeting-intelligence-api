-- Transactional P5-18 commitment carry-forward acceptance.
-- Run only against isolated local/non-production Supabase. All fixture writes roll back.
begin;

select set_config('app.test_owner_id', :'owner_id', true);
select set_config('app.test_other_owner_id', :'other_owner_id', true);

do $acceptance$
declare
    v_owner uuid := current_setting('app.test_owner_id')::uuid;
    v_other uuid := current_setting('app.test_other_owner_id')::uuid;
    v_source_meeting uuid := gen_random_uuid();
    v_target_meeting uuid := gen_random_uuid();
    v_other_meeting uuid := gen_random_uuid();
    v_due_meeting uuid := gen_random_uuid();
    v_source_id uuid := gen_random_uuid();
    v_due_source_id uuid := gen_random_uuid();
    v_suggested_id uuid := gen_random_uuid();
    v_carried jsonb;
    v_due_carried jsonb;
    v_carried_id uuid;
    v_count integer;
begin
    if v_owner = v_other
       or not exists (select 1 from auth.users where id = v_owner)
       or not exists (select 1 from auth.users where id = v_other) then
        raise exception 'AT-P5-18-000: two distinct synthetic auth.users identities are required';
    end if;

    insert into public.meetings (id, owner_id, source)
    values
        (v_source_meeting, v_owner, 'web'),
        (v_target_meeting, v_owner, 'web'),
        (v_due_meeting, v_owner, 'web'),
        (v_other_meeting, v_other, 'web');

    insert into public.action_items (
        id, owner_id, meeting_id, text, assignee, due_date, status, review_state
    ) values
        (v_source_id, v_owner, v_source_meeting, 'Send the revised proposal', 'Alex',
         date '2026-12-15', 'open', 'confirmed'),
        (v_due_source_id, v_owner, v_source_meeting, 'Confirm the launch date', 'Priya',
         date '2026-12-16', 'open', 'confirmed'),
        (v_suggested_id, v_owner, v_source_meeting, 'Review the draft', 'Sam',
         null, 'open', 'suggested');

    -- Default carry-forward preserves source due date and business fields.
    v_carried := public.carry_forward_action_item_commitment(
        v_owner, v_source_id, v_target_meeting, null, false, v_owner
    );
    v_carried_id := (v_carried->>'id')::uuid;
    if v_carried->>'meeting_id' <> v_target_meeting::text
       or v_carried->>'carried_from' <> v_source_id::text
       or v_carried->>'text' <> 'Send the revised proposal'
       or v_carried->>'assignee' <> 'Alex'
       or v_carried->>'due_date' <> '2026-12-15'
       or v_carried->>'review_state' <> 'confirmed'
       or v_carried->>'status' <> 'open' then
        raise exception 'AT-P5-18-001: carry-forward did not preserve owner-reviewed commitment data';
    end if;

    if not exists (
        select 1 from public.action_items
         where id = v_source_id and owner_id = v_owner and carried_to = v_carried_id
    ) then
        raise exception 'AT-P5-18-002: source commitment was not linked to its carried copy';
    end if;
    if not exists (
        select 1 from public.action_item_events
         where owner_id = v_owner
           and action_item_id = v_carried_id
           and event_type = 'carried_forward'
           and from_action_item_id = v_source_id
           and to_action_item_id = v_carried_id
           and from_meeting_id = v_source_meeting
           and to_meeting_id = v_target_meeting
           and actor_id = v_owner
    ) then
        raise exception 'AT-P5-18-003: carry-forward event is missing or has incorrect provenance';
    end if;

    -- A source item can be carried only once; retries must not create duplicate descendants.
    begin
        perform public.carry_forward_action_item_commitment(
            v_owner, v_source_id, v_due_meeting, null, false, v_owner
        );
        raise exception 'AT-P5-18-004: already-carried source was carried a second time';
    exception when sqlstate '55000' then
        null;
    end;

    -- A target meeting owned by another user must be indistinguishable from a missing target.
    begin
        perform public.carry_forward_action_item_commitment(
            v_owner, v_due_source_id, v_other_meeting, null, false, v_owner
        );
        raise exception 'AT-P5-18-005: cross-owner target meeting was accepted';
    exception when sqlstate 'P0002' then
        null;
    end;

    -- Explicit due-date change is opt-in and records the previous and new values.
    v_due_carried := public.carry_forward_action_item_commitment(
        v_owner, v_due_source_id, v_due_meeting, date '2026-12-22', true, v_owner
    );
    if v_due_carried->>'due_date' <> '2026-12-22' then
        raise exception 'AT-P5-18-006: explicitly supplied due date was not applied';
    end if;
    if not exists (
        select 1 from public.action_item_events
         where owner_id = v_owner
           and action_item_id = (v_due_carried->>'id')::uuid
           and event_type = 'due_date_changed'
           and metadata->>'previous_due_date' = '2026-12-16'
           and metadata->>'due_date' = '2026-12-22'
    ) then
        raise exception 'AT-P5-18-007: explicit due-date change lacks audit evidence';
    end if;

    -- Suggested/unreviewed commitments cannot be carried forward.
    begin
        perform public.carry_forward_action_item_commitment(
            v_owner, v_suggested_id, v_target_meeting, null, false, v_owner
        );
        raise exception 'AT-P5-18-008: suggested commitment was carried without confirmation';
    exception when sqlstate '55000' then
        null;
    end;

    select count(*) into v_count
      from public.action_item_events
     where owner_id = v_owner
       and action_item_id = v_carried_id
       and event_type = 'carried_forward';
    if v_count <> 1 then
        raise exception 'AT-P5-18-009: carry-forward did not create exactly one audit event';
    end if;
end
$acceptance$;

rollback;
