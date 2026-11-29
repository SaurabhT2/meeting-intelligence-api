# Meeting Intelligence — Phase 0 and Phase 1 Comprehensive Test Suite

**Scope:** Phase 0 (Foundation, identity, security and data governance) and Phase 1 (meeting capture, audio ingestion, transcription, diarisation and meeting summaries).

**Out of scope:** Phase 2 workspace features, Phase 3 cross-meeting Q&A, Phase 4 Executive Memory / Decision Ledger / Commitment Ledger, and Phases 5+.

**Test data:** Use only the approved non-production Supabase project and dedicated test accounts. Create two independent users, User A and User B. Use synthetic audio only; do not upload personal or production recordings.

**Execution status:** This file defines the acceptance cases. A case is not considered passed until an automated or documented execution result is attached. Merely having a test written is not a pass.

## 1. Test execution contract

Each test must record:
- Test ID and build/commit under test.
- Test layer: API, database/RLS, storage, worker, Android, Web or end-to-end.
- Preconditions and test identity.
- Input/fixture identifiers (never credentials or access tokens).
- Actual result, expected result, pass/fail/blocked and evidence link.
- For asynchronous work: job ID, attempt count, terminal state and relevant timestamps.

### Required test identities and fixtures

| Fixture | Definition |
|---|---|
| User A | Authenticated owner of the primary test meeting |
| User B | Separate authenticated user used for isolation/negative tests |
| Anonymous | No Authorization header or invalid/expired token |
| Audio-S | Valid synthetic audio, approximately 30 seconds, one speaker, clear English |
| Audio-M | Valid synthetic audio, approximately 3 minutes, two speakers, clear English |
| Audio-N | Valid synthetic audio with non-English speech supported by the configured model |
| Audio-Q | Valid audio with silence, background noise and low-volume speech segments |
| Audio-B | Corrupt/truncated audio payload with an audio-looking filename |
| Audio-L | Valid audio at the documented maximum supported size/duration |
| Audio-X | Valid audio exceeding the documented size/duration limit |
| Transcript fixture | Known reference transcript with punctuation and speaker turns |
| Summary fixture | Known meeting transcript containing decisions, actions, owners and dates |

All fixtures must be generated or synthetic. Record codec, sample rate, channel count, duration and file size with each audio fixture.

## 2. Phase 0 — Foundation, identity, security and data governance

### P0-A. Service availability and API contract

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P0-API-001 | P0 | Request the health endpoint with the service available. | Returns the documented success status and health payload; does not expose secrets, environment variables or internal stack traces. |
| P0-API-002 | P0 | Request health while the database dependency is unavailable, if dependency health is part of the contract. | Reports dependency degradation accurately; does not falsely report full readiness. |
| P0-API-003 | P0 | Fetch the OpenAPI document. | Document is valid JSON; declared API version, paths, request schemas and response schemas match the running API. |
| P0-API-004 | P1 | Send an unsupported HTTP method to a known API route. | Returns the documented 405 response; no mutation occurs. |
| P0-API-005 | P1 | Send an unknown API path. | Returns a consistent 404 response without internal implementation details. |
| P0-API-006 | P1 | Send malformed JSON to a JSON endpoint. | Returns a controlled 4xx validation response; process remains healthy. |
| P0-API-007 | P1 | Send a request with an unsupported content type. | Returns a controlled 4xx response; request is not silently interpreted as valid input. |
| P0-API-008 | P1 | Send oversized JSON metadata beyond the documented request limit. | Request is rejected with a controlled size/validation response; service memory remains stable. |

### P0-B. Authentication and session validation

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P0-AUTH-001 | P0 | Call every protected API route without an Authorization header. | Request is rejected with 401; no user-owned data is returned or changed. |
| P0-AUTH-002 | P0 | Call a protected route with a malformed bearer token. | Request is rejected with 401; no unhandled exception. |
| P0-AUTH-003 | P0 | Call a protected route with a random/invalidly signed JWT. | Request is rejected with 401. |
| P0-AUTH-004 | P0 | Call a protected route with an expired JWT. | Request is rejected with 401. |
| P0-AUTH-005 | P0 | Call a protected route with a JWT whose issuer is incorrect. | Request is rejected with 401. |
| P0-AUTH-006 | P0 | Call a protected route with a JWT whose audience is incorrect, where audience validation is configured. | Request is rejected with 401. |
| P0-AUTH-007 | P0 | Call a protected route with a valid User A JWT. | Request is authenticated as User A; owner identity is derived from verified claims, not request-supplied owner fields. |
| P0-AUTH-008 | P0 | Supply a valid User A JWT but put User B's owner/user ID in the request body or query. | Server ignores/rejects the spoofed identity; operation remains scoped to User A. |
| P0-AUTH-009 | P1 | Refresh or replace an expired session using the supported client auth flow. | A valid new session works; the expired token remains rejected. |
| P0-AUTH-010 | P1 | Revoke/sign out User A's session, then reuse the revoked credential where revocation is supported by the auth design. | Revoked credential cannot access protected resources according to the documented revocation semantics. |

### P0-C. Authorization, ownership and tenant isolation

Run each applicable case against meetings, audio objects, transcripts, transcription jobs, generated artifacts/summaries and any user profile/settings rows in scope.

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P0-ISO-001 | P0 | User A creates a meeting. User A reads it. | User A can read the meeting and only its own fields/data. |
| P0-ISO-002 | P0 | User B attempts to read User A's meeting by guessing/using its UUID. | No data disclosure; return 404 or 403 consistently with the API contract. |
| P0-ISO-003 | P0 | User B attempts to update User A's meeting by UUID. | Mutation is rejected; original record remains unchanged. |
| P0-ISO-004 | P0 | User B attempts to delete User A's meeting by UUID. | Deletion is rejected; User A's record remains available. |
| P0-ISO-005 | P0 | User B attempts to retrieve User A's audio object using its storage path/key. | Storage denies access; no signed URL or object bytes are disclosed. |
| P0-ISO-006 | P0 | User B attempts to retrieve User A's transcript by meeting ID or transcript ID. | No transcript content or metadata is disclosed. |
| P0-ISO-007 | P0 | User B attempts to retrieve User A's transcription job by job ID. | No job status, error details or payload is disclosed. |
| P0-ISO-008 | P0 | User B attempts to retrieve User A's summary/artifact by artifact ID or meeting ID. | No summary or artifact content is disclosed. |
| P0-ISO-009 | P0 | User A submits a create/update request with owner_id set to User B. | Server derives ownership from the authenticated principal or rejects the field; User B cannot become owner through client input. |
| P0-ISO-010 | P0 | User A attempts to attach User B's transcript, audio object or artifact to an A-owned meeting. | Cross-owner association is rejected by API and database constraints/policies. |
| P0-ISO-011 | P0 | Query list endpoints as User A when both users have records. | Results contain only User A's rows; pagination/counts do not leak User B's records. |
| P0-ISO-012 | P0 | Repeat isolation checks through direct Supabase REST/Data API access using each user's authenticated JWT. | RLS enforces the same owner boundary independently of API-layer checks. |
| P0-ISO-013 | P0 | Attempt select, insert, update and delete on each user-owned table using User B's JWT against User A's row. | Every unauthorized operation is denied or returns zero affected rows; no policy permits cross-user access. |
| P0-ISO-014 | P0 | Attempt to bypass ownership by changing meeting_id, owner_id and storage path independently. | No cross-tenant read, write, association or deletion is possible. |
| P0-ISO-015 | P1 | User A lists their records while User B creates/deletes records concurrently. | User A's list remains owner-scoped and pagination remains internally consistent. |

### P0-D. Database integrity, constraints and migrations

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P0-DB-001 | P0 | Apply the complete migration chain to a clean non-production database. | Migrations apply in order without manual intervention or errors. |
| P0-DB-002 | P0 | Apply the migration chain a second time using the project's supported migration mechanism. | Migration state is consistent; no duplicate objects or destructive reapplication. |
| P0-DB-003 | P0 | Inspect all Phase 0/1 user-owned tables and verify RLS is enabled. | RLS is enabled on every table that stores user-owned or sensitive data. |
| P0-DB-004 | P0 | Inspect policies for each user-owned table. | Policies enforce authenticated owner scope for select/insert/update/delete as required; no permissive public policy exposes private data. |
| P0-DB-005 | P0 | Attempt to insert a meeting without required owner/identity fields. | Database rejects invalid row; no orphan meeting is created. |
| P0-DB-006 | P0 | Attempt to create a transcript referencing a nonexistent meeting. | Foreign-key/integrity constraint rejects the row. |
| P0-DB-007 | P0 | Attempt to create a transcript whose owner differs from its meeting owner. | Database rejects the inconsistent ownership association. |
| P0-DB-008 | P0 | Attempt to create duplicate active transcription jobs for the same idempotency key, if idempotency is part of the job contract. | Uniqueness/idempotency mechanism prevents duplicate active work. |
| P0-DB-009 | P1 | Insert invalid enum/status values for meeting, transcript or job state. | Database rejects values outside the supported state model. |
| P0-DB-010 | P1 | Insert invalid negative duration, timestamp ordering or impossible size metadata where constraints exist. | Invalid values are rejected or normalized according to the documented contract. |
| P0-DB-011 | P1 | Delete a meeting with dependent audio/transcript/artifact/job records. | Referential behavior matches the documented deletion policy; no unintended orphaned private data remains. |
| P0-DB-012 | P1 | Inspect migration rollback/recovery strategy in a disposable database. | Recovery procedure is documented and can restore a consistent schema/data state; never test destructive rollback on production. |

### P0-E. Storage, privacy and secrets

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P0-SEC-001 | P0 | Inspect storage bucket access configuration for meeting audio. | Bucket is private; anonymous/public read is disabled. |
| P0-SEC-002 | P0 | Attempt anonymous download of an uploaded audio object. | Download is denied. |
| P0-SEC-003 | P0 | Attempt User B download of User A's object. | Download is denied by storage policy. |
| P0-SEC-004 | P0 | Request a signed URL as the owning user. | URL is issued only after ownership validation and has the configured short expiry. |
| P0-SEC-005 | P0 | Attempt to reuse an expired signed URL. | Access is denied after expiry. |
| P0-SEC-006 | P0 | Inspect API responses and application logs after authentication and upload requests. | No access token, refresh token, service-role key, signing secret or raw credential is logged or returned. |
| P0-SEC-007 | P0 | Scan repository and built client artifacts for Supabase service-role keys or private signing secrets. | No privileged server secret is embedded in Android/Web client bundles or committed source. |
| P0-SEC-008 | P0 | Verify server-to-Supabase privileged operations use server-side configuration only. | Privileged credentials are never accepted from or exposed to clients. |
| P0-SEC-009 | P1 | Upload a filename containing path traversal strings (../, encoded separators, absolute paths). | Object is stored under a server-generated/validated key; no path traversal or overwrite outside the user's namespace. |
| P0-SEC-010 | P1 | Upload HTML/script content with an audio extension and request it through the app. | Content is not executed; MIME/content validation and safe download headers prevent script execution. |
| P0-SEC-011 | P1 | Inspect CORS preflight for an allowed client origin. | Only configured origins/methods/headers are allowed; credentials policy matches the authentication design. |
| P0-SEC-012 | P1 | Send a cross-origin request from an unapproved origin. | Browser cannot read protected response; server does not reflect arbitrary origins. |
| P0-SEC-013 | P1 | Trigger repeated invalid-auth requests and repeated expensive upload/transcription submissions. | Configured abuse controls/rate limits apply; service remains available. |
| P0-SEC-014 | P1 | Submit strings containing SQL/HTML/script payloads in meeting title, filename and metadata. | Values are safely parameterized/encoded; no SQL injection or stored/reflected XSS. |
| P0-SEC-015 | P1 | Verify deletion/privacy behavior for a user's meeting and associated audio/transcript. | Deletion follows the documented retention/deletion contract and does not leave accessible copies or orphan objects. |

### P0-F. Reliability and operational behavior

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P0-OPS-001 | P1 | Restart the API during normal idle operation. | Service returns to healthy state; no schema/data corruption. |
| P0-OPS-002 | P1 | Make Supabase temporarily unavailable during a read request. | API returns a controlled dependency error; no misleading success response. |
| P0-OPS-003 | P1 | Make Supabase temporarily unavailable during a write request. | API reports failure clearly; no partial success is represented as complete. |
| P0-OPS-004 | P1 | Inspect logs for a request that fails validation and one that fails due to a dependency. | Logs include correlation/request IDs and safe diagnostic context, not credentials or full sensitive audio/transcript payloads. |
| P0-OPS-005 | P1 | Send concurrent requests using the same request/correlation ID and different users. | Logs and traces remain attributable to the correct request and user without mixing tenant data. |

## 3. Phase 1 — Meeting capture, audio ingestion, transcription, diarisation and summaries

### P1-A. Meeting creation and metadata lifecycle

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P1-MTG-001 | P0 | User A creates a meeting with valid title, source and start time. | Meeting is created once, owned by User A, and returned with a stable ID and documented initial state. |
| P1-MTG-002 | P0 | Create a meeting with title omitted when title is optional. | Meeting is accepted with the documented default/nullable title behavior. |
| P1-MTG-003 | P1 | Create a meeting with empty/whitespace-only title when title is required. | Request is rejected with field-level validation. |
| P1-MTG-004 | P1 | Create a meeting with title at the maximum allowed length. | Request succeeds and title is preserved without truncation. |
| P1-MTG-005 | P1 | Create a meeting with title exceeding the maximum length. | Request is rejected; no partial meeting is created. |
| P1-MTG-006 | P1 | Create a meeting with invalid source value. | Request is rejected with supported source values documented. |
| P1-MTG-007 | P1 | Create a meeting with end time earlier than start time. | Request is rejected or normalized only if that behavior is explicitly documented. |
| P1-MTG-008 | P1 | Retrieve meeting detail after creation. | Correct meeting metadata and lifecycle state are returned. |
| P1-MTG-009 | P1 | Update editable meeting metadata. | Only permitted fields change; owner, identity and immutable timestamps cannot be overwritten. |
| P1-MTG-010 | P1 | List meetings for User A with multiple pages of records. | Stable ordering, correct page boundaries and no duplicates/missing rows across pages. |
| P1-MTG-011 | P0 | User B retrieves, updates or deletes User A's meeting. | All operations are denied without disclosing meeting existence/content. |
| P1-MTG-012 | P1 | Delete a meeting that has no audio/transcript yet. | Meeting follows documented deletion behavior; subsequent retrieval is unavailable. |

### P1-B. Audio recording, upload and object lifecycle

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P1-AUD-001 | P0 | Upload Audio-S for a meeting owned by User A. | Upload succeeds; object is private and linked to the correct meeting and owner. |
| P1-AUD-002 | P0 | Upload Audio-M with two speakers. | Upload succeeds and metadata reflects actual duration/format/size. |
| P1-AUD-003 | P1 | Upload a supported audio codec/container. | File is accepted and stored without unintended byte modification. |
| P1-AUD-004 | P1 | Upload each documented unsupported codec/container. | Request is rejected with a clear supported-format error. |
| P1-AUD-005 | P1 | Upload Audio-B (corrupt/truncated file). | Validation/transcoding fails safely; no successful transcription state is recorded. |
| P1-AUD-006 | P1 | Upload Audio-L at the documented maximum size/duration. | Upload is accepted if all limits are met; metadata and object are complete. |
| P1-AUD-007 | P1 | Upload Audio-X beyond the documented maximum. | Upload is rejected before expensive processing; no orphan object or job remains. |
| P1-AUD-008 | P1 | Upload a zero-byte file. | Request is rejected; no transcription job is enqueued. |
| P1-AUD-009 | P1 | Upload a file whose extension and MIME type disagree. | Server validates actual content/allowed format; does not trust filename extension alone. |
| P1-AUD-010 | P1 | Interrupt the upload mid-transfer. | Partial object is not treated as a completed recording; retry can safely resume/restart according to contract. |
| P1-AUD-011 | P1 | Retry the same upload request after a client timeout. | Idempotency behavior prevents duplicate meeting/audio/job records or clearly creates a new version by contract. |
| P1-AUD-012 | P0 | User B attempts upload to a meeting owned by User A. | Request is rejected; no cross-owner object or association is created. |
| P1-AUD-013 | P1 | Upload two recordings to the same meeting if multiple recordings are supported. | Each recording has distinct identity and correct ordering/association; no overwrite unless explicitly requested. |
| P1-AUD-014 | P1 | Download uploaded audio as User A. | Exact original bytes or documented normalized asset are returned; content length and integrity hash match. |
| P1-AUD-015 | P0 | Download uploaded audio as User B or Anonymous. | Access is denied. |
| P1-AUD-016 | P1 | Delete the source meeting/recording according to product deletion flow. | Storage object and dependent records follow the defined deletion policy; no public/orphan copy remains. |
| P1-AUD-017 | P1 | Verify recording metadata after upload: duration, size, codec, sample rate, channels and timestamps. | Metadata is accurate and derived from validated media where applicable, not blindly trusted from client fields. |
| P1-AUD-018 | P1 | Upload an audio file with Unicode, spaces and reserved characters in its filename. | File is accepted safely; display filename is preserved while storage key remains safe. |

### P1-C. Transcription job creation, queueing and worker lifecycle

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P1-JOB-001 | P0 | Upload a valid recording and inspect job creation. | Exactly one eligible transcription job is enqueued and linked to the correct owner, meeting and recording. |
| P1-JOB-002 | P0 | Inspect initial job state. | Job begins in the documented queued/pending state with attempt count zero (or documented initial value). |
| P1-JOB-003 | P1 | Worker claims an available job. | Job atomically transitions to processing and receives a lease/claim owner and timestamp. |
| P1-JOB-004 | P0 | Run two workers concurrently against one queued job. | Only one worker obtains the active claim; duplicate transcription does not occur. |
| P1-JOB-005 | P1 | Worker claims a job and completes before lease expiry. | Job transitions to succeeded; result metadata and completion time are persisted. |
| P1-JOB-006 | P1 | Worker crashes after claim and before processing. | Expired lease makes job safely reclaimable; attempt count and history are correct. |
| P1-JOB-007 | P1 | Worker crashes after transcription but before result persistence. | Retry does not create duplicate transcript rows or inconsistent success state. |
| P1-JOB-008 | P1 | Worker reports a transient provider/model/storage error. | Job retries according to configured policy with bounded attempts/backoff. |
| P1-JOB-009 | P1 | Worker reports a permanent unsupported/corrupt-media error. | Job enters terminal failed state; no endless retry loop. |
| P1-JOB-010 | P1 | Exhaust the configured retry limit using a deterministic failing worker fixture. | Job becomes terminally failed; final error category is safe and actionable. |
| P1-JOB-011 | P1 | Attempt to complete a job using the wrong worker/lease token. | Completion is rejected; another worker's active job cannot be overwritten. |
| P1-JOB-012 | P1 | Attempt to complete an already completed job a second time. | Operation is idempotent or rejected; transcript/result is not duplicated. |
| P1-JOB-013 | P1 | Submit duplicate job-enqueue requests with the same idempotency key. | One logical job is created and the same job identity is returned. |
| P1-JOB-014 | P1 | Cancel a queued job, if cancellation is supported. | Job transitions to cancelled and is not claimed by a worker. |
| P1-JOB-015 | P1 | Cancel a processing job, if cancellation is supported. | Cancellation follows the documented cooperative/terminal behavior; late worker completion cannot incorrectly mark it succeeded. |
| P1-JOB-016 | P1 | Query job status as its owner during queued, processing, succeeded and failed states. | Correct state and safe progress/error metadata are returned at each transition. |
| P1-JOB-017 | P0 | Query or mutate User A's job as User B. | No job information is disclosed and no state change is possible. |
| P1-JOB-018 | P1 | Verify job-to-meeting-to-recording ownership and foreign-key consistency. | All linked records have consistent owner and source IDs. |
| P1-JOB-019 | P1 | Simulate worker restart while jobs are queued. | Jobs remain durable and are eventually claimable after restart. |
| P1-JOB-020 | P1 | Run a backlog of multiple jobs with configured worker concurrency. | No job is lost; concurrency limits are respected; each job reaches one valid terminal state. |

### P1-D. Transcript generation and persistence

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P1-TRN-001 | P0 | Transcribe Audio-S using the configured production-path ASR adapter in test mode. | Non-empty transcript is produced and linked to the correct meeting/recording. |
| P1-TRN-002 | P1 | Compare Audio-S output against its reference transcript. | Word error rate/character error rate is measured and meets the Phase 1 acceptance threshold defined by the product team. |
| P1-TRN-003 | P1 | Transcribe Audio-M with two distinct speakers. | Transcript contains the expected speech content and speaker segmentation where diarisation is enabled. |
| P1-TRN-004 | P1 | Transcribe Audio-N in a supported non-English language. | Correct language is detected or selected; transcript is produced in the expected script/language. |
| P1-TRN-005 | P1 | Transcribe Audio-Q containing silence and noise. | Silence/noise does not create excessive fabricated text; uncertain sections are handled conservatively. |
| P1-TRN-006 | P1 | Transcribe a recording with no detectable speech. | Empty/no-speech outcome is represented explicitly; system does not fabricate a transcript. |
| P1-TRN-007 | P1 | Verify transcript text, language, model/provider and timestamps after completion. | Persisted transcript metadata matches the worker result and documented schema. |
| P1-TRN-008 | P1 | Verify segment timestamps are monotonic and within recording duration. | Segment start/end values are valid, ordered and bounded by media duration. |
| P1-TRN-009 | P1 | Verify punctuation and paragraph/segment boundaries on reference fixture. | Transcript formatting follows configured normalization; source text is not silently dropped. |
| P1-TRN-010 | P1 | Verify numbers, dates, names and acronyms in a controlled fixture. | Recognized values are retained as emitted by the model; no unsupported post-processing substitutions. |
| P1-TRN-011 | P1 | Verify transcript content is persisted exactly once after successful job completion. | One canonical transcript/result exists for the job; retries do not duplicate it. |
| P1-TRN-012 | P1 | Fetch transcript immediately after job success. | API returns the persisted final transcript, not stale intermediate content. |
| P1-TRN-013 | P1 | Fetch transcript while job is still processing. | API returns documented pending/partial behavior; it does not claim a final transcript exists prematurely. |
| P1-TRN-014 | P1 | Verify transcript revision/update behavior if re-transcription is supported. | New version is traceable; previous version is retained or replaced according to the versioning contract. |
| P1-TRN-015 | P0 | User B requests transcript by meeting ID and transcript ID. | Both access paths are denied. |
| P1-TRN-016 | P1 | Simulate transcript persistence failure after ASR returns successfully. | Job is not marked succeeded until durable result persistence succeeds; retry/recovery is possible. |
| P1-TRN-017 | P1 | Simulate malformed/empty ASR provider response. | Worker validates provider output and marks controlled failure; invalid transcript is not persisted as success. |
| P1-TRN-018 | P1 | Verify transcript retrieval for a long recording with pagination/chunking if applicable. | All segments can be retrieved in order without gaps, duplication or truncation. |

### P1-E. Speaker diarisation and speaker metadata

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P1-DIA-001 | P1 | Run diarisation on Audio-M with two clearly distinct speakers. | Two speaker identities are produced for the expected turns, within the defined diarisation error threshold. |
| P1-DIA-002 | P1 | Run diarisation on Audio-S with one speaker. | One speaker is assigned; no spurious additional speaker is created. |
| P1-DIA-003 | P1 | Run diarisation on overlapping speech. | Overlap is represented according to model capability; timestamps remain valid and no crash occurs. |
| P1-DIA-004 | P1 | Run diarisation on Audio-Q with noisy/low-volume sections. | Uncertain speaker attribution is marked/handled conservatively rather than confidently misattributed. |
| P1-DIA-005 | P1 | Verify each diarised segment references a speaker identity present in the speaker metadata. | No dangling speaker IDs; speaker references are consistent. |
| P1-DIA-006 | P1 | Verify speaker turns are ordered and bounded by recording duration. | Valid chronological timing; no negative or out-of-range timestamps. |
| P1-DIA-007 | P1 | Rename a speaker label through a supported user-facing operation, if available. | Display label changes without rewriting the underlying segment timing or merging unrelated speakers. |
| P1-DIA-008 | P1 | Verify speaker labels persist after reload/re-login. | Speaker metadata is durable and remains associated with the correct meeting/transcript. |
| P1-DIA-009 | P0 | User B attempts to read or alter User A's speaker labels/segments. | Cross-owner access and mutation are denied. |
| P1-DIA-010 | P1 | Run transcription when diarisation provider/model is unavailable. | System follows the documented fallback: transcript may succeed without diarisation or job fails explicitly; no false diarisation success is recorded. |

### P1-F. Meeting summary and structured extraction

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P1-SUM-001 | P0 | Generate a summary from a completed reference transcript. | A non-empty summary is generated and linked to the correct meeting and transcript version. |
| P1-SUM-002 | P1 | Generate a summary for a short meeting. | Summary is concise and does not invent details absent from the transcript. |
| P1-SUM-003 | P1 | Generate a summary for a long meeting. | Summary captures major topics and conclusions without silently omitting the central outcome. |
| P1-SUM-004 | P1 | Use a transcript containing explicit decisions. | Decisions/conclusions are extracted and distinguishable from general discussion. |
| P1-SUM-005 | P1 | Use a transcript containing explicit action items with named owners and due dates. | Action text, owner and due date are extracted accurately when stated. |
| P1-SUM-006 | P1 | Use a transcript containing an action item without an owner. | Owner remains unknown/null; model does not invent a person. |
| P1-SUM-007 | P1 | Use a transcript containing an action item without a due date. | Due date remains unknown/null; model does not fabricate a date. |
| P1-SUM-008 | P1 | Use a transcript containing tentative suggestions and rejected proposals. | Summary does not misrepresent suggestions/rejections as approved decisions. |
| P1-SUM-009 | P1 | Use a transcript containing conflicting statements about a date or decision. | Conflict/uncertainty is represented; summary does not silently choose one unsupported value. |
| P1-SUM-010 | P1 | Use a transcript with no explicit action items. | Action-item collection is empty or explicitly says none identified; no fabricated tasks. |
| P1-SUM-011 | P1 | Use a transcript with no explicit decisions. | Decision/conclusion section does not invent a formal decision. |
| P1-SUM-012 | P1 | Verify generated summary structure against the Phase 1 schema. | Required fields and JSON types are valid; optional fields are null/empty per contract. |
| P1-SUM-013 | P1 | Force the summarization provider to return malformed JSON. | Response is validated; controlled retry/failure occurs; malformed artifact is not stored as successful. |
| P1-SUM-014 | P1 | Force summarization provider timeout/rate limit. | Retry/backoff or terminal failure follows policy; transcription result remains intact. |
| P1-SUM-015 | P1 | Regenerate a summary after transcript revision. | Summary is associated with the correct transcript version; stale summary is not presented as current. |
| P1-SUM-016 | P1 | Retrieve summary after logout/login as User A. | Summary persists and is visible to its owner. |
| P1-SUM-017 | P0 | User B attempts to retrieve User A's summary/artifact. | Request is denied. |
| P1-SUM-018 | P1 | Compare summary claims, decisions and actions against source transcript. | Every factual claim is supported by the transcript; unsupported details are absent. |
| P1-SUM-019 | P1 | Generate summary for an empty/no-speech transcript. | Explicit no-content outcome; no hallucinated meeting summary or actions. |
| P1-SUM-020 | P1 | Verify summary generation is idempotent for the same meeting/transcript version and request key. | Duplicate request does not create conflicting duplicate current summaries. |

### P1-G. End-to-end client journeys

These cases are end-to-end acceptance gates. They must be run through the actual supported client/API/worker path, not simulated solely by inserting database rows.

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P1-E2E-001 | P0 | Android: User A signs in, creates a meeting, records or selects Audio-S, uploads it and sees upload completion. | Meeting and audio appear in User A's account with the correct status; no manual database intervention. |
| P1-E2E-002 | P0 | Web: User A signs in and views the meeting created through Android. | Same meeting metadata is visible; cross-client synchronization uses the same backend record. |
| P1-E2E-003 | P0 | Complete upload → queued job → worker processing → transcript persistence for Audio-S. | State transitions are visible and durable; transcript is accessible from the meeting detail. |
| P1-E2E-004 | P1 | Complete upload → transcription → diarisation for Audio-M. | Transcript and speaker turns are displayed consistently in the client. |
| P1-E2E-005 | P0 | Complete transcription → summary generation for a reference meeting. | Summary and structured conclusions/actions appear in the meeting detail and persist after refresh. |
| P1-E2E-006 | P0 | User A signs out; User B signs in on the same client/device. | User B sees no User A meeting, audio, transcript or summary data. |
| P1-E2E-007 | P0 | User B manually opens a deep link to User A's meeting. | Access is denied; no cached/private data is rendered. |
| P1-E2E-008 | P1 | Interrupt client network during upload, restore network and retry. | User sees accurate status; upload recovers or fails clearly without duplicate meeting/job records. |
| P1-E2E-009 | P1 | Close/reopen app or refresh browser while transcription is processing. | Client restores the correct meeting/job state from backend; it does not rely only on in-memory state. |
| P1-E2E-010 | P1 | Open the same meeting on Android and Web after transcription completes. | Both clients show the same transcript/summary version and consistent status. |
| P1-E2E-011 | P1 | Trigger a transcription failure using Audio-B. | Client displays a recoverable, understandable failure state; no false completed state or fabricated transcript. |
| P1-E2E-012 | P1 | Complete a full Audio-M journey and inspect the evidence bundle. | Evidence includes meeting ID, recording metadata, job transitions, transcript, speaker segments, summary and test result without secrets or raw credentials. |

## 4. Coverage and release acceptance rules

### Phase 0 release gate

Phase 0 is accepted only when:
1. All P0-AUTH, P0-ISO, P0-DB and P0-SEC cases pass.
2. RLS is verified using two distinct authenticated users against the actual Supabase Data API, not only by inspecting policy definitions.
3. No service-role key or privileged secret is present in client artifacts, logs or API responses.
4. The clean-database migration test passes.
5. Any P0 failure blocks Phase 0 acceptance.

### Phase 1 release gate

Phase 1 is accepted only when:
1. Meeting creation, upload, durable job processing, transcript persistence and summary generation pass through the real application path.
2. The supported audio formats, size/duration limits and error behavior are explicitly verified.
3. Transcript timing and speaker references satisfy structural integrity checks.
4. Summary decisions/actions are grounded in the source transcript; missing owners/dates are not invented.
5. Android-to-Web synchronization and user isolation pass.
6. Any P0 failure blocks Phase 1 acceptance.

### Evidence and reporting requirements

The final report must show separate totals for:
- Cases defined.
- Cases automated.
- Cases executed.
- Passed.
- Failed.
- Blocked/not run.
- Skipped (with reason).

Do not count SQL assertions, UI test functions and manual test cases as interchangeable units without showing the test layer. Do not report a phase as complete merely because its test file exists.

### Acceptance thresholds that must be set before execution

The repository/product contract must define numeric thresholds for:
- Maximum upload size and duration.
- Supported audio containers/codecs/sample rates.
- Upload timeout and retry behavior.
- Transcription retry count and backoff.
- Transcript quality target (WER/CER) per supported language/audio fixture.
- Diarisation quality target (DER or equivalent) for the reference fixture.
- Summary factuality/coverage rubric and minimum score.
- API response-time and concurrent job throughput targets.

Until those values are agreed and encoded as fixtures/assertions, the corresponding performance/quality tests can execute and report measurements, but must not be marked as passing a numeric SLA that has not been defined.
