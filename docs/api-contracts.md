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
| POST | `/api/v1/meetings/{meeting_id}/notes` | Generate and persist structured meeting notes |
| GET | `/api/v1/meetings/{meeting_id}/notes` | Retrieve latest generated meeting notes |

## Authentication and ownership

All meeting and transcription endpoints require `Authorization: Bearer <Supabase access token>`. The API verifies signature, issuer, audience, expiry, and subject. The service-role key is server-side only. API reads and writes are owner-scoped. RLS remains enabled.

## W0.7 — meeting notes

The notes endpoint reads the persisted transcript and optional timestamped segments/speaker labels, then calls a private OpenAI-compatible LLM endpoint. Compatible local servers include Ollama, LM Studio, and llama.cpp server. Configure `MEETING_NOTES_BASE_URL`, `MEETING_NOTES_MODEL`, and optionally `MEETING_NOTES_API_KEY`.

The default model name is `qwen2.5:7b-instruct`; it is a configurable model identifier, not an assertion that the model is already installed. A local Ollama example is `http://127.0.0.1:11434/v1`. If the API runs on a different machine, configure a private reachable address; do not expose the LLM port publicly. The service requests JSON output and validates it against the notes schema before saving a `meeting_artifacts` record.

Generated fields: title, executive summary, key points, decisions, action items (owner and due date remain null unless explicit), open questions, participants. Evidence timestamps are included when supported by the transcript. The service does not invent decisions, owners, or deadlines. Notes generation is a separate explicit action; it is not automatically run on every transcript.

Long meetings are summarized in bounded transcript windows rather than silently truncated. `MEETING_NOTES_CHUNK_CHARS` controls each window (default 16,000 characters), `MEETING_NOTES_MAX_CHUNKS` caps the number of model calls (default 40), and `MEETING_NOTES_MAX_TRANSCRIPT_CHARS` sets the overall input ceiling (default 640,000 characters). Timestamped segments are kept with their original start times and speaker IDs. Partial outputs are merged with duplicate evidence items removed; owners and due dates remain null unless supported by the source. The endpoint remains a synchronous, explicit action, so very long meetings can take several model calls.

## W0.8 — speaker diarization

Speaker diarization is optional and disabled by default. Enable with `DIARIZATION_ENABLED=true`, install `pip install -e ".[diarization]"`, and configure `DIARIZATION_HF_TOKEN` with access to the selected gated Hugging Face model. Default model: `pyannote/speaker-diarization-3.1`. Configure `DIARIZATION_DEVICE=cpu` for the conservative default or `cuda` after validating GPU memory. Optional minimum/maximum speaker counts can constrain the pipeline.

The worker diarizes the same temporary audio file after ASR, maps diarization turns to Whisper timestamped segments using temporal overlap, and persists `speaker_id` on each segment plus a speaker roster with speaking duration. Labels are anonymous (Speaker 1, Speaker 2, ...), not real-world identity claims. The diarization model/provider is stored with the transcript. If diarization is disabled, the transcript path remains unchanged and all speaker fields are empty/null.

The pyannote model may require accepting its model terms on Hugging Face. A token and model access are required; no token is committed to the repository. GPU diarization can increase VRAM use; CPU is the safe default for a single-GPU workstation running ASR. Run a real multi-speaker sample before choosing CUDA.

## W0.5 — private audio and GPU inference

Client requests an upload session, uploads directly to a private Supabase Storage bucket using a short-lived signed URL, then completes the upload. The worker downloads audio and runs faster-whisper. Provision the private bucket with `python -m app.storage.setup`. Default ASR model is `medium`, CUDA, `int8_float16` as a starting configuration for the current RTX 3070-class GPU. Validate actual VRAM and throughput with representative recordings.

## W0.6 — Android offline sync

Android can continue transcribing locally. It sends final transcript text with a stable `client_event_id` to `POST /api/v1/meetings/sync`; retries return the original meeting/transcript IDs. Audio stays on the phone unless separately uploaded.

## Configuration and safety

- `JOB_STORE_BACKEND=disabled` is the safe default; `supabase` enables durable storage.
- `WHISPER_MODEL_SIZE=medium`, `WHISPER_DEVICE=cuda`, `WHISPER_COMPUTE_TYPE=int8_float16`.
- `DIARIZATION_ENABLED=false` by default.
- `MEETING_NOTES_BASE_URL` is unset by default; notes generation fails closed until configured.
- Keep Supabase service-role keys, Hugging Face tokens, and LLM API keys in server/worker secrets only.
- The SQL migrations are committed for review only and have not been applied to any Supabase project. No service is deployed by this PR.
