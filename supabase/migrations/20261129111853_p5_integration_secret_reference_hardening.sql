
revoke all on public.integration_connections, public.webhook_subscriptions
    from anon, authenticated;
grant select on public.integration_connections, public.webhook_subscriptions
    to authenticated;
grant select,insert,update,delete on public.integration_connections,
    public.webhook_subscriptions to service_role;
