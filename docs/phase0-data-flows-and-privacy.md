# Meeting Intelligence — Phase 0 data-flow and privacy map

**Review date:** 29 December 2026  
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

## Client-specific upload paths observed on main

- **Android local mode:** transcription is performed on the phone. Original audio remains in app-private storage; transcript text and meeting metadata may sync to the workspace.
- **Android Shared GPU mode:** the user selects Shared GPU and confirms a per-upload dialog before the original audio is sent. The client creates a transcription job through the API, uploads to the private Storage bucket using a signed URL, and completes the job through the API.
- **Web upload:** current Web main commit `6e297b3aea06bf063b6e89c47804fa78ccb7c1ad` presents an explicit upload-consent checkbox before the upload action. The handler rejects upload without consent, then creates the job, uploads to the private Storage bucket using the signed upload token, and calls the API completion endpoint. Web CI run [51795525114](https://github.com/SaurabhT2/meeting-intelligence-web/actions/runs/51795525114) passed lint, TypeScript, production build and authenticated Playwright acceptance (19 passed, 3 skipped).
- **iOS recording/upload:** current iOS main commit `3a75b1cfe9c1aee3d371d3d90afc1c6d66e1813c` keeps the recording local until the user confirms the Shared GPU upload alert. The alert states that original audio leaves the iPhone and is uploaded to the private workspace; confirmation triggers the upload. iOS CI run [51795972060](https://github.com/SaurabhT2/meeting-intelligence-ios/actions/runs/51795972060) passed syntax, Info.plist, security-invariant, Phase 6 contract, timezone/DST and simulator-build checks.
- **Local worker:** the API persists durable jobs; the owner-controlled Windows/WSL2 worker retrieves private audio, performs local Faster-Whisper inference and writes results to Supabase. Notes and assistant jobs use the configured local inference endpoint; the endpoint's actual location must be verified from private worker configuration, not inferred from the app UI.
- **Boundary:** a successful upload or API job creation does not prove that the local worker is online, the job completed, or retention/deletion has occurred. Use the relevant job, worker and Storage evidence for those stages.

## Security and storage controls observed

- Supabase Auth uses PKCE magic-link authentication in the Android client; the iOS README documents Keychain-backed sessions.
- Mobile clients use the Supabase publishable key and user session. Service-role credentials are required only by the API and worker and must never be shipped in client configuration.
- The `meeting-audio` bucket is private, has a 50 MiB size limit and an explicit MIME allowlist.
- Shared upload uses short-lived signed upload URLs. The authenticated live-chunk Storage insert policy is scoped to the caller's own `live/{uid}/...` prefix.
- The live-session and live-chunk Postgres policies enforce owner identity and session/chunk state. The five policies now use `(select auth.uid())` without weakening their predicates.
- `worker_heartbeats` is service-managed: RLS is enabled, client table privileges are revoked, and `service_role` has the required CRUD grants.

## Retention and deletion status

- The live-chunk Storage bucket is private, but privacy is not the same as deletion.
- P0-19 now has a final-transcript marker schema: `live_sessions.final_transcript_id` is owner-validated against the final transcript, and `final_transcript_marked_at` records when the marker was set. The service-role-only `mark_live_session_final_transcript` RPC is present in the hosted schema.
- The opt-in cleanup worker now requires a closed session, a non-null final-transcript ID and marker timestamp older than the configured retention cutoff, and all chunks in a terminal state before deleting that session's chunk objects. Orphan objects are considered separately after their configured age and only when no chunk record exists.
- The marker RPC is not yet wired into final-transcript completion, and cleanup remains disabled by default. The schema and worker gate therefore do not establish that the end-to-end retention lifecycle is active. No objects have been deleted by this code.
- The configured default windows are 24 hours for closed sessions and 24 hours for orphans. Do not promise immediate live-audio deletion or a fixed effective retention duration until the marker producer is wired, the owner approves the policy, and a real Storage cleanup pass is verified.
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
| P0-11 | Web and iOS integration | Web main CI [51795525114](https://github.com/SaurabhT2/meeting-intelligence-web/actions/runs/51795525114) passed lint/typecheck/build and authenticated Playwright (19 passed, 3 skipped); iOS main CI [51795972060](https://github.com/SaurabhT2/meeting-intelligence-ios/actions/runs/51795972060) passed syntax/security/contracts and simulator build. Authenticated API integration and physical-device acceptance remain |
| P0-14 | UI privacy copy | Verify every mode's consent and disclosure text against this matrix |
| P0-19 | Live-chunk retention | Owner-approved retention window; enable only after approval; verify completed-session deletion, orphan sweep, retries and object-not-found behavior |
| P0-16 | Cloud model and product direction | Owner decision recorded before any cloud routing or hosting changes |

## Source notes

This map was refreshed on 1 December 2026 against the Android/iOS READMEs, API worker configuration, repository code, live-session/chunk schema and Storage policy inspection in the existing Whisper test-data Supabase project. Web main CI run 46660065873 and iOS main CI run 46691570760 provide build/test evidence only; they do not establish physical-device, production-runtime or full cross-client acceptance. Where implementation or runtime evidence was not available, the status is explicitly marked unverified.
