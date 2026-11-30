create or replace function public.create_webhook_subscription(
    p_owner_id uuid,p_name text,p_target_url text,p_event_types text[],p_secret text
) returns jsonb
language plpgsql security definer
set search_path = pg_catalog, public, vault
as $function$
declare
    v_secret_id uuid;
    v_row public.webhook_subscriptions%rowtype;
begin
    if p_target_url !~ '^https://' or length(trim(p_name)) not between 1 and 120
       or length(p_secret) < 32 then
        raise exception 'Invalid webhook subscription' using errcode = '22023';
    end if;
    v_secret_id := vault.create_secret(
        p_secret,
        'webhook-' || p_owner_id::text || '-' || gen_random_uuid()::text,
        'Meeting Intelligence webhook signing material'
    );
    insert into public.webhook_subscriptions(owner_id, name, target_url, secret_ref, event_types)
    values (
        p_owner_id, trim(p_name), p_target_url, v_secret_id,
        coalesce(nullif(p_event_types, '{}'), array['action.execution_succeeded'])
    )
    returning * into v_row;
    return jsonb_build_object(
        'subscription', jsonb_build_object(
            'id', v_row.id, 'name', v_row.name, 'target_url', v_row.target_url,
            'event_types', v_row.event_types, 'enabled', v_row.enabled,
            'created_at', v_row.created_at
        ),
        'secret', p_secret
    );
end
$function$;
