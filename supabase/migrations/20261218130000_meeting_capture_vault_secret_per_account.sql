-- Make meeting-capture Vault secrets unique per provider account.
-- Existing connection references are preserved; reconnects continue updating their current secret.

create or replace function public.store_meeting_capture_credentials(
    p_owner_id uuid,
    p_provider text,
    p_external_account_id text,
    p_granted_scopes text[],
    p_metadata jsonb,
    p_access_token text,
    p_refresh_token text,
    p_expires_at bigint
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, vault
as $$
declare
    v_secret_id uuid;
    v_secret_name text;
    v_connection public.meeting_capture_connections%rowtype;
begin
    if p_provider not in ('google_meet', 'microsoft_teams', 'zoom')
       or p_owner_id is null
       or coalesce(trim(p_external_account_id), '') = ''
       or coalesce(length(p_access_token), 0) < 10
       or coalesce(length(p_refresh_token), 0) < 10 then
        raise exception 'Invalid meeting capture OAuth credential payload'
            using errcode = '22023';
    end if;

    -- Serialize reconnect/first-connect operations for this exact provider account.
    perform pg_advisory_xact_lock(
        hashtextextended(
            p_owner_id::text || ':' || p_provider || ':' || p_external_account_id,
            0
        )
    );

    select credential_secret_id
      into v_secret_id
      from public.meeting_capture_connections
     where owner_id = p_owner_id
       and provider = p_provider
       and external_account_id = p_external_account_id
     for update;

    if v_secret_id is null then
        -- The legacy secret name omitted external_account_id, so two accounts
        -- belonging to one owner collided. Use a stable, non-reversible account key.
        v_secret_name := 'mi-capture-' || p_provider || '-' || p_owner_id::text
            || '-' || encode(digest(p_external_account_id, 'sha256'), 'hex');

        -- Recover an earlier secret if a previous attempt created it before the
        -- connection row was committed. This makes first-connect retries idempotent.
        select id
          into v_secret_id
          from vault.secrets
         where name = v_secret_name
         for update;

        if v_secret_id is null then
            v_secret_id := vault.create_secret(
                jsonb_build_object(
                    'access_token', p_access_token,
                    'refresh_token', p_refresh_token,
                    'expires_at', p_expires_at
                )::text,
                v_secret_name,
                'Meeting capture OAuth credentials; service-role access only'
            );
        else
            perform vault.update_secret(
                v_secret_id,
                jsonb_build_object(
                    'access_token', p_access_token,
                    'refresh_token', p_refresh_token,
                    'expires_at', p_expires_at
                )::text,
                null,
                'Meeting capture OAuth credentials; service-role access only'
            );
        end if;
    else
        -- Preserve the existing secret UUID for established connections.
        perform vault.update_secret(
            v_secret_id,
            jsonb_build_object(
                'access_token', p_access_token,
                'refresh_token', p_refresh_token,
                'expires_at', p_expires_at
            )::text,
            null,
            'Meeting capture OAuth credentials; service-role access only'
        );
    end if;

    insert into public.meeting_capture_connections (
        owner_id, provider, external_account_id, status, granted_scopes,
        credential_secret_id, metadata, connected_at, last_error_code, updated_at
    ) values (
        p_owner_id, p_provider, p_external_account_id, 'connected',
        coalesce(p_granted_scopes, array[]::text[]), v_secret_id,
        coalesce(p_metadata, '{}'::jsonb), now(), null, now()
    )
    on conflict (owner_id, provider, external_account_id)
    do update set
        status = 'connected',
        granted_scopes = excluded.granted_scopes,
        credential_secret_id = excluded.credential_secret_id,
        metadata = excluded.metadata,
        connected_at = now(),
        last_error_code = null,
        updated_at = now()
    returning * into v_connection;

    return jsonb_build_object(
        'connection_id', v_connection.id,
        'provider', v_connection.provider,
        'status', v_connection.status,
        'external_account_id', v_connection.external_account_id
    );
end;
$$;

revoke all on function public.store_meeting_capture_credentials(
    uuid, text, text, text[], jsonb, text, text, bigint
) from public, anon, authenticated;
grant execute on function public.store_meeting_capture_credentials(
    uuid, text, text, text[], jsonb, text, text, bigint
) to service_role;
