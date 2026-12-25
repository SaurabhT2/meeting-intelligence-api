# Google Calendar event listing and incremental sync

The authenticated endpoint `GET /api/v1/integrations/google/calendar/events` reads one provider page from the primary calendar. The server-managed sync endpoint persists a bounded event snapshot and its incremental cursor for the authenticated owner.

## Server-managed sync

Call `POST /api/v1/integrations/google/calendar/sync`.

- The first sync uses a bounded initial window. If `time_min` is omitted, it defaults to 90 days before the current UTC time. Optional `time_max` may bound the other end.
- `max_results` is the Google page size (1–2500; defaults to 2500).
- `max_pages` bounds work per request (1–5; defaults to 5).
- If the response says `status=syncing` and `has_more=true`, call the same endpoint again without time bounds. The pending page cursor and original query window are stored server-side.
- Once the final page is processed, the API persists Google's `nextSyncToken`. Subsequent calls use that cursor for incremental changes.
- Initial and incremental requests use the same `singleEvents=true` and `showDeleted=true` parameters so recurring instances and cancellation tombstones remain consistent. `orderBy` is intentionally omitted because Google disallows it with `syncToken`. Provider events are upserted by (owner, provider event ID); cancelled events remain as tombstones so clients can remove them from their active calendar view.
- Event snapshots intentionally omit attendee lists and other unneeded provider fields. They include event status, title, description, location, start/end values and time zones, provider update time, ETag and event link.

The sync state is available from `GET /api/v1/integrations/google/calendar/sync-state`; locally synchronized events are available from `GET /api/v1/integrations/google/calendar/synced-events`. Both are owner-scoped. Sync tokens and OAuth credentials are not returned to clients.

If Google rejects an incremental cursor with HTTP 410, the API clears the stale cursor and returns HTTP 409 with `GOOGLE_CALENDAR_SYNC_TOKEN_EXPIRED`. The next sync call starts a new bounded initial sync. A full time-window query cannot be combined with an existing incremental cursor.

## Scheduled/background synchronization

The existing `p5-workflow-worker` Edge Function is invoked by the existing one-minute Supabase Cron job. It now also claims due Calendar syncs using `claim_due_google_calendar_syncs`, which:
- selects only connected Google Calendar integrations that granted the Calendar Events scope;
- uses `FOR UPDATE SKIP LOCKED` and a two-minute owner lease to prevent concurrent syncs;
- limits each invocation to one owner and two provider pages to stay within the existing worker invocation budget;
- resumes a saved page cursor on the next tick, schedules successful incremental syncs every 15 minutes, and backs off transient failures for five minutes.

Set these Supabase Edge Function secrets before enabling this path in a hosted environment:

- `GOOGLE_OAUTH_CLIENT_ID`
- `GOOGLE_OAUTH_CLIENT_SECRET`

If either secret is absent, background Calendar sync is skipped and the existing workflow/webhook worker behavior continues. Refreshed access tokens are held in memory for the current sync invocation; the long-lived refresh token remains in Vault. No credentials or provider sync tokens are exposed to clients.

The migration and Edge Function changes in this branch are code only. They do not alter a hosted database, deploy an Edge Function, set secrets, or access a live Google account. The existing Cron job is reused; no additional schedule is created.

## One-page provider listing

The authenticated endpoint `GET /api/v1/integrations/google/calendar/events` supports:

- `time_min` and `time_max`: optional RFC 3339 bounds for an initial listing.
- `page_token`: provider pagination token returned by the previous page.
- `sync_token`: provider incremental-sync token returned after a completed initial listing.
- `max_results`: page size from 1 to 2500; defaults to 100.

A request with `sync_token` must not include `time_min` or `time_max`.

## Security and execution boundaries

- All user-facing routes require the normal authenticated API session and derive owner identity from the verified bearer token.
- Credentials are retrieved server-side for the authenticated owner; OAuth tokens and sync cursors are not returned to the client.
- The existing refresh-token flow is used when the access token needs refreshing.
- Event snapshots and cursor state are stored in service-role-only tables with RLS enabled and no direct client grants or policies.
- Listing and background synchronization are read-only. Creating, updating and deleting Calendar events execute only through the existing approved-workflow queue.
- CI uses deterministic HTTP mocks and synthetic owner IDs; no live Google account is accessed.

## Approved Calendar event mutations

External Calendar writes use the existing workflow action and approval lifecycle. The worker accepts these Calendar action types only after the action has been approved and claimed:

- `create_calendar_event`: deterministic event ID derived from the approved workflow action ID, making replay safe.
- `update_calendar_event`: requires `event_id`, the `expected_etag` observed when the approval was prepared, and a non-empty `updates` object. Only `summary`, `description`, `location`, `start`, `end` and `attendees` may be changed. The worker merges those approved fields into the current full event resource and uses conditional GET/PUT with `If-Match`, preserving unrelated provider fields and avoiding the higher quota cost of PATCH.
- `delete_calendar_event`: requires `event_id` and `expected_etag`.

Updates and deletions first retrieve the current provider event, compare its ETag with the approved ETag, and send the mutation with the HTTP `If-Match` precondition. A mismatch or provider HTTP 412 is recorded as `GOOGLE_CALENDAR_EVENT_CONFLICT` and is never automatically retried. The owner must review the latest event and submit a new action for approval. Attendee notifications default to `none`; sending notifications requires the approved payload to explicitly select `all` or `externalOnly`.

## Production acceptance and safety gates

The API, background worker and migration changes must pass CI and local Supabase migration/acceptance checks before deployment. Hosted deployment and live-account acceptance are separate gates.

Google Meet Workspace Events / Pub/Sub attendee-event ingestion remains disabled until the billing-account-wide meter is authoritative, fresh, complete and reconciled, and the 85% circuit breaker is enforced at every provisioning, renewal and delivery boundary. The open PR #116 is only a fail-closed foundation; it does not provide the authoritative billing feed or a provider-enforced spending cap. No Pub/Sub resources, billing settings or paid infrastructure may be created as part of this work.

The Calendar REST sync and approved event actions remain usable independently of the Pub/Sub event-capture gate.
