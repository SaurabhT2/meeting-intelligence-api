# API contracts

Base prefix: `/api/v1`

## Design rules

1. Android and web clients use the same versioned backend contract.
2. Android offline transcription remains client-side and can sync without uploading audio.
3. Audio upload is an explicit user action and uses a short-lived signed URL to a private bucket.
4. Server inference is provider-neutral; the first local provider is faster-whisper on a CUDA workstation.
5. Long-running transcription is asynchronous and represented by a stable job ID.
6. Transcripts, timestamped segments, speaker attribution, and generated meeting notes are persisted separately.
7. API errors use stable machine-readable codes.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health/live` | Process liveness |
| GET | `/health/ready` | Application readiness |
| GET | `/api/v1/meta` | API identity and capabilities |
| GET | `/api/v1/providers` | Provider capability discovery |
| GET | `/api/v1/me` | Verified caller identity |
| POST | `/api/v1/transcriptions/upload` | Create job and signed audio-upload URL |
| POST | `/api/v1/transcriptions/{job_id}/complete-upload` | Verify object exists and enqueue job |
| GET | `/api/v1/transcriptions/{job_id}` | Read an owner-scoped job |
| POST | `/api/v1/transcriptions/{job_id}/cancel` | Cancel upload-pending or queued job |
| POST | `/api/v1/meetings/sync` | Idempotently sync an Android offline transcript |
| GET | `/api/v1/meetings/{meeting_id}` | Read meeting, transcript, segments and speakers |
| POST | `/api/v1/meetings/{meeting_id}/notes` | Queue structured meeting-notes generation (HTTP 202) |
| GET | `/api/v1/meetings/{meeting_id}/notes/status` | Read latest meeting-notes job status |
| GET | `/api/v1/meetings/{meeting_id}/notes/jobs/{job_id}` | Poll an owner-scoped meeting-notes job |
| GET | `/api/v1/meetings/{meeting_id}/notes` | Retrieve latest persisted meeting notes |

## Authentication and ownership

All meeting and transcription endpoints require `Authorization: Bearer <Supabase access token>`. The API verifies signature, issuer, audience, expiry, and subject. The service-role key is server-side only. API reads and writes are owner-scoped. RLS remains enabled.

## W0.7 / M2.0 — shared asynchronous meeting notes

Meeting notes are an explicit action from either Android or web. `POST /api/v1/meetings/{meeting_id}/notes` validates the owner-scoped meeting and transcript, then creates or reuses a durable row in `meeting_notes_jobs` and returns HTTP 202 with a job ID and status. When notes already exist, the default request returns the existing artifact rather than creating a duplicate. Pass `{"regenerate": true}` to explicitly request a fresh generation.

Clients poll `GET /api/v1/meetings/{meeting_id}/notes/jobs/{job_id}` or query `GET /api/v1/meetings/{meeting_id}/notes/status`. Once the job is succeeded, clients retrieve the shared artifact through `GET /api/v1/meetings/{meeting_id}/notes`. Both applications therefore read the same persisted `meeting_artifacts` record. A notes job is completed in the same database transaction that writes its artifact; a succeeded job cannot be visible before the notes have been saved.

The Vercel API does not call back into a workstation or hold a synchronous request open to an LLM. The PC's persistent local agent polls the queue, loads the transcript and timestamped segments from Supabase, calls the local OpenAI-compatible Ollama endpoint, validates the structured JSON against the notes schema, and persists the artifact. The queue uses leases, heartbeats and bounded retries. If the PC is offline, the job remains queued until the local agent starts again.

For this Windows/WSL2 setup, the one-command launcher connects the WSL worker to Ollama running on Windows through a private relay bound to the WSL host-gateway interface. Ollama itself remains on Windows localhost. No Cloudflare tunnel, public model endpoint, or inbound internet port is needed. The default model is `qwen2.5:7b`; it must already be installed in Ollama. The launcher writes the private worker URL/model configuration and does not expose the model API key to Android or web clients.

Generated fields: title, executive summary, key points, decisions, action items (owner and due date remain null unless explicit), open questions, participants. Evidence timestamps are included when supported by transcript segments. The service does not invent decisions, owners, or deadlines. Long meetings are summarized in bounded transcript windows rather than silently truncated. `MEETING_NOTES_CHUNK_CHARS` controls each window (default 16,000 characters), `MEETING_NOTES_MAX_CHUNKS` caps model calls (default 40), and `MEETING_NOTES_MAX_TRANSCRIPT_CHARS` sets the overall input ceiling (default 640,000 characters). Timestamped segments keep their original start times and speaker IDs. Partial outputs are merged with duplicate evidence removed.

## W0.8 — speaker diarization

Speaker diarization is optional and disabled by default. Enable with `DIARIZATION_ENABLED=true`, install `pip install -e ".[diarization]"`, and configure `DIARIZATION_HF_TOKEN` with access to the selected gated Hugging Face model. Default model: `pyannote/speaker-diarization-3.1`. Configure `DIARIZATION_DEVICE=cpu` for the conservative default or `cuda` after validating GPU memory. Optional minimum/maximum speaker counts can constrain the pipeline.

The worker diarizes the same temporary audio file after ASR, maps diarization turns to Whisper timestamped segments using temporal overlap, and persists `speaker_id` on each segment plus a speaker roster with speaking duration. Labels are anonymous (Speaker 1, Speaker 2, ...), not real-world identity claims. The diarization model/provider is stored with the transcript. If diarization is disabled, the transcript path remains unchanged and all speaker fields are empty/null.

The pyannote model may require accepting its model terms on Hugging Face. A token and model access are required; no token is committed to the repository. GPU diarization can increase VRAM use; CPU is the safe default for a single-GPU workstation running ASR. Run a real multi-speaker sample before choosing CUDA.

## W0.5 — private audio and GPU inference

Client requests an upload session, uploads directly to a private Supabase Storage bucket using a short-lived signed URL, then completes the upload. The worker downloads audio and runs faster-whisper. Provision the private bucket with `python -m app.storage.setup`. Default ASR model is `medium`, CUDA, `int8_float16` as a starting configuration for the current RTX 3070-class GPU. Validate actual VRAM and throughput with representative recordings.

## P0-01 / P0-02 — live transcription beta

Live capture is an Android beta path that is separate from the final full-recording transcription:

1. Android creates an owner-scoped row in `public.live_sessions` through the Supabase Data API.
2. The capture service encodes 16 kHz mono AAC and emits approximately 30-second ADTS chunks. Paused time is excluded from timestamps.
3. Each chunk is uploaded with the signed-in user's JWT to the private `meeting-audio` bucket under `live/{owner_id}/{session_id}/{chunk_index}.aac`.
4. Android inserts the matching `public.live_chunks` row. The insert policy verifies the caller owns the session, the session is recording, the object path matches the caller/session/chunk, and the initial queue state is valid.
5. The local GPU agent claims chunks in order through `rpc/claim_live_chunk`. Claims use a lease; expired leases are returned to the queue.
6. The live-chunk worker reuses the Faster-Whisper processor, supplies the previous successful chunk as prompt context, and writes provisional text/segments through `rpc/complete_live_chunk`. Failures use `rpc/fail_live_chunk` with bounded retries.
7. Android polls completed chunk rows and displays provisional text. The full recording is still processed through the normal transcription path; live text is not the final transcript of record.

The local worker scheduler checks queues in strict priority order: live chunks, interactive meeting Q&A, meeting notes, then batch transcription. Model work is serialized through a single GPU semaphore in this process; it does not preempt an active inference task.

**Retention caveat:** P0-19 has an opt-in server-side cleanup path and final-transcript marker schema/RPC applied to the hosted Whisper project. Cleanup remains disabled. Eligibility is fail-closed: the session must be closed, `final_transcript_id` and `final_transcript_marked_at` must be present, the marker must be older than `LIVE_CHUNK_RETENTION_HOURS`, and every chunk must be terminal. The marker RPC is not yet wired into final-transcript completion, so no session currently becomes eligible through the complete producer-to-cleanup path. Orphan-object cleanup is separately gated. No live-audio objects have been deleted.

## P0-09 — structured API errors

All API errors include an X-Request-ID response header and a backward-compatible JSON envelope:

```json
{
  "detail": "Human-readable message",
  "error": {
    "code": "HTTP_409",
    "message": "Human-readable message",
    "retryable": false
  },
  "request_id": "correlation-id"
}
```

- HTTP errors use a stable HTTP_<status> code unless the endpoint supplies an explicit code.
- Validation errors use VALIDATION_ERROR, are non-retryable, and omit raw input values.
- Unhandled server errors use INTERNAL_SERVER_ERROR, return a generic client message, and log the request ID for server-side correlation.
- Existing detail is preserved so current Android/Web/iOS clients remain compatible while they adopt the structured fields.

## P0-15 — release feature flags

GET /api/v1/features returns the current release switches:

- live_transcription
- shared_gpu_transcription
- meeting_notes
- meeting_assistant
- cloud_inference

Flags are controlled by environment variables and all five optional capabilities default to disabled when their environment variables are absent: `FEATURE_LIVE_TRANSCRIPTION_ENABLED`, `FEATURE_SHARED_GPU_TRANSCRIPTION_ENABLED`, `FEATURE_MEETING_NOTES_ENABLED`, `FEATURE_MEETING_ASSISTANT_ENABLED`, and `FEATURE_CLOUD_INFERENCE_ENABLED`. Notes and assistant are reported unavailable when the configured local inference endpoint is absent; assistant additionally requires an explicit owner ID. Enable a capability only in an environment whose release configuration and dependencies have been reviewed. Clients must fail closed when this endpoint cannot be loaded and must not infer availability from a local UI toggle alone. The API also enforces the Shared GPU transcription, meeting-notes and meeting-assistant flags at their creation/enqueue routes; direct HTTP calls cannot bypass a disabled client capability. Existing notes and already-created job status remain readable, and upload completion is allowed for a job created while the capability was enabled.

## W0.6 — Android offline sync

Android can continue transcribing locally. It sends final transcript text with a stable `client_event_id` to `POST /api/v1/meetings/sync`; retries return the original meeting/transcript IDs. Audio stays on the phone unless separately uploaded.

## Configuration and safety

- `JOB_STORE_BACKEND=disabled` is the safe default; `supabase` enables durable storage.
- `WHISPER_MODEL_SIZE=medium`, `WHISPER_DEVICE=cuda`, `WHISPER_COMPUTE_TYPE=int8_float16`.
- `DIARIZATION_ENABLED=false` by default.
- `MEETING_NOTES_BASE_URL` is configured privately by the local worker launcher; the hosted API only enqueues notes jobs.
- Keep Supabase service-role keys and Hugging Face tokens in worker-only secrets. Never include them in Android/browser builds.
- The notes-job schema and API implementation are merged to API main. The hosted Whisper project has the required migrations applied and catalog-verified. This does not imply an application deployment: the local Windows/WSL2 worker must be running and configured with the approved `MEETING_NOTES_BASE_URL`, model and owner ID. No Vercel deployment is implied.


## Phase 6 — contextual and location intelligence (V2.3)

All routes require a verified Supabase bearer token. The API derives `owner_id` from the verified JWT; clients cannot submit an owner identity.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/locations/preferences` | Read global location and exact-precision consent |
| GET | `/api/v1/locations/meetings` | List owner-scoped meetings for the location workspace picker |
| GET | `/api/v1/locations/meetings/{meeting_id}/consent` | Read the current per-meeting consent state |
| PATCH | `/api/v1/locations/preferences` | Enable/disable global location; exact precision is a separate opt-in |
| PUT | `/api/v1/locations/meetings/{meeting_id}/consent` | Grant or revoke per-meeting consent |
| POST | `/api/v1/locations/meetings/{meeting_id}/snapshots` | Idempotently upsert one start/end snapshot |
| GET | `/api/v1/locations/meetings/{meeting_id}/snapshots` | Read snapshots for one meeting |
| GET | `/api/v1/locations/search` | Search by venue, meeting title, date, entity, or radius |
| POST | `/api/v1/locations/snapshots/{snapshot_id}/associations` | Explicitly associate a snapshot with an account or project |
| DELETE | `/api/v1/locations/snapshots/{snapshot_id}/associations/{entity_id}` | Remove one explicit association |
| GET | `/api/v1/locations/briefings/{entity_id}` | Return consented locations explicitly associated with an account/project |
| GET | `/api/v1/locations/travel-timeline` | Chronological start/end snapshots with straight-line distances; optional `event_id` limits it to one event |
| GET | `/api/v1/locations/export` | Export location preferences, consent, snapshots, links, consent events, venues and events |
| DELETE | `/api/v1/locations/snapshots/{snapshot_id}` | Delete one location snapshot |
| DELETE | `/api/v1/locations/meetings/{meeting_id}` | Delete only location data for one meeting |
| GET | `/api/v1/locations/venues` | List the caller's saved venues (approximate coordinates only) |
| POST | `/api/v1/locations/venues` | Save a venue from one of the caller's consented snapshots; coordinates are always rounded to 3 decimals |
| DELETE | `/api/v1/locations/venues/{venue_id}` | Delete one saved venue (labels already applied to snapshots are unchanged) |
| GET | `/api/v1/locations/snapshots/{snapshot_id}/venue-suggestions` | Suggest the caller's own saved venues within their radius; read-only, never applied automatically |
| PUT | `/api/v1/locations/snapshots/{snapshot_id}/venue` | Apply a user-confirmed venue (`venue_id` or free-text `venue_label`) or clear it |
| GET | `/api/v1/locations/meetings/{meeting_id}/map` | Tile-free map view model: plotted start/end points, scale bar, uncertainty and a handoff disclosure; `consent_required` when consent is not active |
| GET | `/api/v1/locations/events` | List conference/offsite events with meeting counts |
| POST | `/api/v1/locations/events` | Create an event (`conference` or `offsite`, up to 31 days, IANA timezone) |
| GET | `/api/v1/locations/events/{event_id}` | Read one event |
| PATCH | `/api/v1/locations/events/{event_id}` | Update an event |
| DELETE | `/api/v1/locations/events/{event_id}` | Delete an event; its meetings are never deleted |
| PUT | `/api/v1/locations/events/{event_id}/meetings/{meeting_id}` | Attach a meeting to an event (a meeting belongs to at most one event; attaching moves it) |
| DELETE | `/api/v1/locations/events/{event_id}/meetings/{meeting_id}` | Detach a meeting from an event |
| GET | `/api/v1/locations/events/{event_id}/briefing` | Event briefing grouped by local day with consented venues and explicitly linked entities |
| DELETE | `/api/v1/locations` | Delete all location data without deleting meetings, transcripts or recordings |

### Privacy and data rules

- Global location tagging is disabled until the owner explicitly enables it.
- Every meeting needs its own active consent. Disabling global location revokes all meeting consents; re-enabling global location does not restore them.
- Exact precision is disabled by default and requires both global and per-meeting exact consent.
- Approximate coordinates are rounded to three decimal places before persistence and checked again by a database constraint.
- A snapshot is only a user-triggered start/end event. The API has no background tracking or continuous location ingestion.
- Venue labels may be entered manually. No reverse geocoding or third-party venue lookup occurs in this API.
- Account associations use the existing `memory_entities.entity_type='account'`; project associations use `entity_type='project'`. Associations are explicit and never inferred from proximity.
- Location-aware meeting preparation includes only explicitly associated locations while global and meeting consent are active. No sensitive inference is generated.
- The travel timeline reports straight-line distance between consecutive captured points; it is not a road route or an estimate of actual travel.
- Location tables have owner-scoped RLS, composite owner/meeting/entity foreign keys, and service-role-only API writes. The API derives the owner from JWT claims and never accepts owner_id from the request body.
- Location export and deletion operate only on the location tables. Deleting location metadata does not delete the source meeting, transcript, notes, decisions, commitments or audio.
- No exact GPS permission is requested by the API; mobile clients must request foreground location only after explicit user action.

The database migrations are `20261129171303_p6_location_intelligence.sql`, `20261129172306_p6_location_integrity_guards.sql`, `20261129172327_p6_location_fk_indexes.sql`, and `20261129172352_p6_location_consent_guard.sql`. The location search RPC is SECURITY INVOKER and executable only by the server-side service role.

## Wave 2 — P2-02 / P2-03 meeting search facets

`GET /api/v1/library/search` accepts optional `from_date`, `to_date`, `meeting_id`, `speaker_id`, `participant`, `customer`, `project`, and `topic` filters in addition to the required text query. Participant, customer, project and topic filters match active owner-scoped memory entities linked to the meeting through an observation the owner has explicitly reviewed as `confirmed` or `corrected`. The entity types are `person`, `account`, `project`, and `topic` respectively; canonical names and exact aliases are accepted. Suggested or rejected observations are not search facets.

`GET /api/v1/library/facets?meeting_ids=<uuid>&meeting_ids=<uuid>` returns the confirmed entity names and types for up to 100 owner-scoped meetings. The API derives the owner from the verified access token. The search RPC is `SECURITY INVOKER`, enforces the owner boundary, and is executable only by `authenticated` and `service_role`.

## Wave 2 — P2-06 / P2-08 named audio clips

- `POST /api/v1/library/meetings/{meeting_id}/clips` creates an owner-scoped clip record and returns a short-lived signed upload URL for a WAV object. Request body: optional stable `id`, `label` (1–160 chars), `start_ms` (>= 0), `end_ms` (> start_ms), and `content_type` (`audio/wav` or `audio/mp4`). Clients upload the exported range directly to the private Storage URL using the returned upload token.
- `POST /api/v1/library/meetings/{meeting_id}/clips/{clip_id}/complete` verifies the private object exists before marking the clip ready. A missing upload returns HTTP 409.
- `GET /api/v1/library/meetings/{meeting_id}/clips` returns owner-scoped clip metadata. Ready clips include a 15-minute signed download URL; pending clips do not expose a download URL.
- `DELETE /api/v1/library/meetings/{meeting_id}/clips/{clip_id}` deletes only the authenticated owner's metadata and corresponding private Storage object.
- Storage paths are generated by the server under `{owner_id}/{meeting_id}/clips/{clip_id}.wav`; clients cannot choose an arbitrary object path. The original meeting audio is never modified. The migration creates a private owner-RLS metadata table and does not alter the existing audio bucket's public/private configuration.

