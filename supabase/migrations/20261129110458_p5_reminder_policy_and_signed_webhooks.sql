create or replace function public.enqueue_action_reminders()
returns integer language plpgsql security definer set search_path=pg_catalog,public
as $$
declare v_count integer := 0;
begin
    insert into public.notifications(owner_id,notification_type,title,body,payload,dedupe_key)
    select a.owner_id,
        case when a.due_date < d.local_day then 'commitment.overdue'
             when a.due_date = d.local_day then 'commitment.due_today'
             else 'commitment.due_soon' end,
        case when a.due_date < d.local_day then 'Overdue commitment'
             when a.due_date = d.local_day then 'Commitment due today'
             else 'Commitment due soon' end,
        a.text,
        jsonb_build_object('action_item_id',a.id,'meeting_id',a.meeting_id,'due_date',a.due_date,
            'assignee',a.assignee,'evidence_start_seconds',a.evidence_start_seconds),
        'action:' || a.id::text || ':day:' || d.local_day::text || ':due:' || a.due_date::text
    from public.action_items a
    left join public.notification_preferences p on p.owner_id=a.owner_id
    cross join lateral (select (now() at time zone coalesce(p.timezone,'UTC'))::date as local_day) d
    where a.status='open' and a.review_state='confirmed' and a.carried_to is null
      and a.due_date is not null and coalesce(p.reminders_enabled,true)
      and ((a.due_date >= d.local_day and (a.due_date-d.local_day)=any(coalesce(p.reminder_lead_days,array[1,0])))
        or (a.due_date < d.local_day and a.due_date >= d.local_day-30))
    on conflict(owner_id,dedupe_key) do nothing;
    get diagnostics v_count = row_count;
    return v_count;
end $$;

revoke all on function public.enqueue_action_reminders() from public,anon,authenticated;
grant execute on function public.enqueue_action_reminders() to service_role;

do $$ begin
    if exists(select 1 from pg_extension where extname='pg_cron') then
        perform cron.unschedule(jobid) from cron.job where jobname='p5-action-reminders';
        perform cron.schedule('p5-action-reminders','*/15 * * * *','select public.enqueue_action_reminders()');
    end if;
end $$;
