# Google Calendar event listing and incremental sync

The authenticated endpoint `GET /api/v1/integrations/google/calendar/events` reads one provider page from the primary calendar. The server-managed sync endpoint persists a bounded event snapshot and its incremental cursor for the authenticated owner.

## Server-managed sync

Call `POST /api/v1/integrations/google/calendar/sync`.

- The first sync uses a bounded initial window. If `time_min` is omitted, it defaults to 90 days before the current UTC time. Optional `time_max` may bound the other end.
- `max_results` is the Google page size (1–2500; defaults to 2500).
- `max_pages` bounds work per request (1–5; defaults to 5).
- If the response says `status=syncing` and `has_more=true`, call the same endpoint again without time bounds. The pending page cursor and original query window are stored server-side.
- Once the final page is processed, the API persists Google's `nextSyncToken`. Subsequent calls use that cursor for incremental changes.
- Provider events are upserted by (owner, provider event ID). Cancelled events are retained as cancellation tombstones so clients can remove them from their active calendar view.
- Event snapshots intentionally omit attendee lists and other unneeded provider fields. They include event status, title, description, location, start/end values and time zones, provider update time, ETag and event link.

The sync state is available from `GET /api/v1/integrations/google/calendar/sync-state`; locally synchronized events are available from `GET /api/v1/integrations/google/calendar/synced-events`. Both are owner-scoped. Sync tokens and OAuth credentials are not returned to clients.

If Google rejects an incremental cursor with HTTP 410, the API clears the stale cursor and returns HTTP 409 with `GOOGLE_CALENDAR_SYNC_TOKEN_EXPIRED`. The next sync call starts a new bounded initial sync. A full time-window query cannot be combined with an existing incremental cursor.

## One-page provider listing

The authenticated endpoint `GET /api/v1/integrations/google/calendar/events` supports:

- `time_min` and `time_max`: optional RFC 3339 bounds for an initial listing.
- `page_token`: provider pagination token returned by the previous page.
- `sync_token`: provider incremental-sync token returned after a completed initial listing.
- `max_results`: page size from 1 to 2500; defaults to 100.

A request with `sync_token` must not include `time_min` or `time_max`.

## Security and execution boundaries

- All routes require the normal authenticated API session and derive owner identity from the verified bearer token.
- Credentials are retrieved server-side for the authenticated owner; OAuth tokens and sync cursors are not returned to the client.
- The existing refresh-token flow is used when the access token needs refreshing.
- Event snapshots and cursor state are stored in service-role-only tables with RLS enabled and no direct client grants or policies.
- Listing is read-only. Creating or updating Calendar events remains a separately approved action.
- CI uses deterministic HTTP mocks and synthetic owner IDs; no live Google account is accessed.

## Remaining P5-13 acceptance

This slice adds persistent event snapshots and incremental cursor state with bounded pagination and expired-token recovery. Scheduled/background synchronization, approval-gated event updates, conflict resolution, live-account acceptance and cross-owner integration acceptance remain separate work and are not claimed complete.
