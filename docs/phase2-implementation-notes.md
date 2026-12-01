# Phase 2 API implementation notes

## Implemented on this branch

- Owner-scoped full-text meeting search using PostgreSQL websearch_to_tsquery, a GIN index and an authenticated API endpoint.
- Persistent meeting bookmarks/highlights with optional labels and notes.
- Persistent human notes with optional transcript timestamp.
- Persistent My Actions records with owner, due date, evidence timestamp and explicit open / done / dropped state.
- Additive Supabase migration with RLS policies tied to auth.uid() and composite foreign keys to the meeting owner.

## API routes

- GET /api/v1/library/search?query=...
- GET|POST /api/v1/library/meetings/{meeting_id}/marks
- DELETE /api/v1/library/meetings/{meeting_id}/marks/{mark_id}
- GET|POST /api/v1/library/meetings/{meeting_id}/human-notes
- DELETE /api/v1/library/meetings/{meeting_id}/human-notes/{note_id}
- GET|POST /api/v1/library/actions
- PATCH|DELETE /api/v1/library/actions/{action_id}

The API derives owner_id from the verified bearer token; clients cannot choose another owner. The service-role repository scopes every read, update and delete by that verified owner.

## Deployment boundary

The migration is committed but has not been applied to the production Supabase project. Deploying it requires a separate, explicit database-change approval. Until it is applied, these endpoints will not be usable against production and will return the repository/database error. The code branch can be validated independently in CI.

## Remaining Phase 2 work

Playback enhancements, folders/tags, audio clips, synced transcript editing, vocabulary/model controls, translation, word-level confidence, audio enhancement, template library and multi-summary support, auto-pipeline, notifications, follow-up drafting, privacy centre/consent, retention/export-all/delete-all, and the Android/Web/iOS client integrations remain to be implemented and validated.
