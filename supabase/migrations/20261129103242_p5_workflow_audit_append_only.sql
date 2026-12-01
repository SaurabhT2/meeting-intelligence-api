
revoke update, delete, truncate on public.workflow_audit_events from service_role;
grant select, insert on public.workflow_audit_events to service_role;
