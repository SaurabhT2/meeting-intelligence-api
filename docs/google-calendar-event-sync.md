# Google Calendar event listing and incremental sync

The authenticated endpoint `GET /api/v1/integrations/google/calendar/events` reads events from the Google Calendar connection owned by the authenticated account.

## Query parameters

- `time_min` and `time_max`: optional RFC 3339 bounds for the initial bounded listing.
- `page_token`: provider pagination token returned by the previous page.
- `sync_token`: provider incremental-sync token returned after a completed initial listing.
- `max_results`: page size from 1 to 2500; defaults to 100.

A request with `sync_token` must not include `time_min` or `time_max`. The API rejects that combination with `GOOGLE_CALENDAR_SYNC_WINDOW_CONFLICT`.

## Security and execution boundaries

- The route requires the normal authenticated API session.
- Credentials are retrieved server-side for the authenticated owner; OAuth tokens are not returned to the client.
- The existing refresh-token flow is used when the access token needs refreshing.
- Listing is read-only. Creating Calendar events remains a separately approved action.
- No live Google account is accessed by CI; provider behavior is covered with deterministic HTTP-mock tests.

## Remaining P5-13 acceptance

This endpoint provides bounded listing and provider pagination/incremental-token support. Persistent cursor storage, scheduled/background synchronization, approval-gated event updates, conflict resolution, live-account acceptance and cross-owner integration acceptance remain separate work and are not claimed complete by this implementation slice.
