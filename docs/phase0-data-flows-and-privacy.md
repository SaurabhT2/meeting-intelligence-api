# Meeting Intelligence — Phase 0 data-flow and privacy map

**Review date:** 30 November 2026  
**Scope:** Android, Web, iOS, API, local GPU worker, Supabase Auth, Postgres and Storage.  
**Status:** Implementation-informed map; items marked unverified are not release claims.

## Data-flow matrix

| Mode | Audio leaves the device? | Processing location | Data persisted | External dependency / disclosure |
|---|---|---|---|---|
| Android local transcription | No, during transcription | On-device whisper.cpp runtime | Original audio remains in app-private storage; transcript text and meeting metadata may sync to the shared workspace | Workspace sync requires network access; the uploaded payload is transcript/metadata, not original audio |
| Shared GPU transcription | Yes | Owner-controlled local GPU worker | Original audio is uploaded to the private `meeting-audio` Storage bucket through a short-lived signed upload URL; job, transcript and meeting metadata are stored in Supabase | User must explicitly choose Shared GPU and confirm that original audio leaves the phone |
| Live transcription beta | Yes, in chunks | Live-chunk worker / configured local inference worker | Chunk objects use the `live/{owner_id}/{session_id}/{chunk_index}.aac` path; `live_sessions` and `live_chunks` hold session state, chunk state, text and segments | Live audio is uploaded before the final transcript exists. Immediate deletion is not currently verified; see P0-19 |
| Meeting notes / summaries | Transcript text leaves the client and is sent by the worker to its configured inference endpoint | Endpoint configured by `MEETING_NOTES_BASE_URL`; commonly a local Ollama/compatible endpoint, but the destination is deployment-configurable | Notes jobs and generated artifacts are stored in Supabase | Do not describe this as local-only unless the configured endpoint is confirmed local. The Phase 0 opt-in cloud-model decision remains open |
| Cloud Q&A / cloud model routing | Not verified as an enabled product path | No approved cloud-routing policy was found in the reviewed Phase 0 configuration | Not asserted | No silent cloud fallback is permitted. Keep this path disabled until the opt-in decision and disclosure are recorded |

## Security and storage controls observed

- Supabase Auth uses PKCE magic-link authentication in the Android client; the iOS README documents Keychain-backed sessions.
- Mobile clients use the Supabase publishable key and user session. Service-role credentials are required only by the API and worker and must never be shipped in client configuration.
- The `meeting-audio` bucket is private, has a 50 MiB size limit and an explicit MIME allowlist.
- Shared upload uses short-lived signed upload URLs. The authenticated live-chunk Storage insert policy is scoped to the caller's own `live/{uid}/...` prefix.
- The live-session and live-chunk Postgres policies enforce owner identity and session/chunk state. The five policies now use `(select auth.uid())` without weakening their predicates.
- `worker_heartbeats` is service-managed: RLS is enabled, client table privileges are revoked, and `service_role` has the required CRUD grants.

## Retention and deletion status

- The live-chunk Storage bucket is private, but privacy is not the same as deletion.
- P0-19 now has an opt-in server-side cleanup worker. It targets closed sessions whose chunks are all terminal and orphan objects older than their configured age. It is disabled by default; no objects have been deleted by this code.
- The proposed default windows are 24 hours for closed sessions and 24 hours for orphans, but the feature remains disabled until the owner approves the policy. The current schema does not link a live session to the final full-transcript record, so the current eligibility gate is closed session + terminal chunks + grace window, not an explicit final-transcript foreign key.
- Do not promise immediate live-audio deletion or a fixed retention duration until the owner approves the policy and a real Storage cleanup pass is verified.
- Meeting deletion/cascade behavior must be validated separately; this document does not claim that every derived object is currently removed.

## Required release disclosures

1. Local transcription: original audio stays on the phone; transcript text and meeting metadata can sync to the workspace.
2. Shared GPU: original audio leaves the phone and is uploaded to the private workspace for processing by the configured GPU worker.
3. Live transcription beta: audio is uploaded in chunks while recording; chunk retention/deletion is not yet verified. Keep the feature labelled beta and do not imply immediate deletion.
4. Notes generation: transcript text is sent to the configured notes inference endpoint. The UI and documentation must not call this local-only unless the endpoint is confirmed local.
5. Cloud model: no silent routing or fallback. Require explicit user opt-in and clear disclosure before enabling.

## Open verification items

| ID | Verification | Evidence needed |
|---|---|---|
| P0-02 | Live capture → chunk upload → worker → live text → final transcript | Automated end-to-end test using the test-data project |
| P0-03 | Two-user owner isolation and signed upload negative cases | Real Postgres/Auth test with two distinct users; wrong-owner and expired-token tests |
| P0-06 | Production API endpoint | Explicit non-preview API host and successful Android/Web/iOS configuration checks |
| P0-11 | Web and iOS integration | Branch-matched builds and API contract tests |
| P0-14 | UI privacy copy | Verify every mode's consent and disclosure text against this matrix |
| P0-19 | Live-chunk retention | Owner-approved retention window; enable only after approval; verify completed-session deletion, orphan sweep, retries and object-not-found behavior |
| P0-16 | Cloud model and product direction | Owner decision recorded before any cloud routing or hosting changes |

## Source notes

This map reflects the current Android/iOS READMEs, API worker configuration and repository code reviewed on 30 November 2026, plus the live-session/chunk schema and Storage policy inspection in the existing Whisper test-data Supabase project. Where implementation or runtime evidence was not available, the status is explicitly marked unverified.
