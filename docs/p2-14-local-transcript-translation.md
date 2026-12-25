# P2-14 — Local transcript translation

## Scope

Translate an existing owner-owned transcript into a selected language using the existing Windows Local Agent and Ollama inference queue. No cloud translation provider or cloud inference path is called.

API:
- `POST /api/v1/meetings/{meeting_id}/transcript-translations`
- `GET /api/v1/meetings/{meeting_id}/transcript-translations/{translation_id}`

Create request:
```json
{
  "transcript_id": "00000000-0000-4000-8000-000000000001",
  "target_language": "hi"
}
```

The optional `Idempotency-Key` header makes client retries return the same translation job. Supported target codes are Arabic, Bengali, Chinese, English, French, German, Gujarati, Hindi, Italian, Japanese, Kannada, Korean, Malayalam, Marathi, Punjabi, Portuguese, Russian, Spanish, Tamil, Telugu and Urdu.

## Execution

1. The API verifies the transcript belongs to the authenticated owner and meeting.
2. It snapshots a SHA-256 fingerprint of source text and segments.
3. The source transcript is split into bounded batches; each batch becomes an owner-scoped `chat_completions` job for the configured local Ollama model (`MEETING_NOTES_MODEL`, default `qwen2.5:7b`).
4. The Local Agent claims and executes these jobs through the existing authenticated `ollama_inference` queue.
5. The client polls the translation resource. The API validates every returned segment index and text, then stores a separate translation.
6. Source timestamps, speaker IDs and other segment metadata are copied unchanged. Each translated segment carries both `original_text` and `translated_text`.

## Privacy and retention

- The original `transcripts` row is never updated.
- Translation rows are owner-scoped and cascade when their source transcript or meeting is deleted.
- Every translation inference job carries `source_transcript_id`; the composite owner/transcript foreign key cascades deletion of queued or processing prompt payloads with the source transcript.
- The local inference queue remains restricted to `service_role`; authenticated users can read only their own translation rows.
- Translation output is stored in the database, not sent to a third-party translation service.
- The existing transcript-retention policy therefore also governs translation artifacts and in-flight translation prompts.

## Limits and failure behaviour

- A single source segment is limited to 8,000 characters per local prompt.
- A translation can contain up to 80 inference batches. Larger transcripts should be split before translation.
- Empty transcripts, unsupported languages, source/target language equality and source changes during processing are rejected or marked failed.
- Invalid, missing, duplicated or reordered model output is not silently accepted. The translation job is marked failed and the original transcript remains intact.
- Local Agent absence leaves the durable job queued; no cloud fallback is attempted.

## Acceptance still required

- Apply the migration to the production Whisper Supabase project.
- Deploy the API change.
- Confirm the Windows Local Agent advertises the configured local chat model and successfully claims a translation job.
- Translate a synthetic English transcript to Hindi and Marathi; verify segment order, timestamps, speaker IDs and original transcript immutability.
- Verify an unauthorized owner cannot retrieve the translation.
- Verify source transcript deletion cascades translation rows and queued/processing inference prompts.
- Do not mark P2-14 fully verified until the production acceptance checks pass.
