# Phase 0 live-chunk pipeline acceptance

This is a manual, no-cost acceptance run against the existing Whisper test-data Supabase
project and the target workstation's local GPU worker. It does not deploy anything and
does not enable retention cleanup.

## Prerequisites

- Run the API branch's local worker with the existing Whisper test project configured.
- Keep `LIVE_CHUNK_RETENTION_ENABLED=false`.
- Sign in to the same Supabase project with an account that can create live sessions and
  upload to its own `live/{auth.uid()}/...` Storage prefix.
- Use a short, consent-cleared speech recording. Do not use another person's private audio.
- Install `ffmpeg` and `ffprobe`; the Python environment needs the API project's `httpx` dependency.

Set these environment variables in the terminal. Do not paste access tokens or service-role
keys into chat or commit them:

- `SUPABASE_URL`
- `SUPABASE_PUBLISHABLE_KEY`
- `SUPABASE_ACCESS_TOKEN` (a user access token for the signed-in test account)

## Run

```bash
python scripts/accept_live_chunk_pipeline.py ./consent-cleared-speech.wav --language en
```

The script encodes the audio into 30-second mono 16 kHz AAC/ADTS chunks, uploads each chunk
using the authenticated user's Storage token, registers the matching `live_chunks` row,
closes the session, and waits for the local GPU worker to process every chunk.

## Pass criteria

- Every uploaded chunk reaches `succeeded`.
- Every successful chunk contains non-empty transcript text.
- The number of terminal chunks equals the number uploaded.
- The worker logs show no lease-loss, storage-download, AAC decode or inference errors.

The script prints the session ID and per-chunk results. Inspect the same session in the Android
live-transcription UI separately to complete device-level acceptance. This script validates
Storage → worker → Postgres; it does not substitute for Android capture/device acceptance or
full-recording transcription verification.
