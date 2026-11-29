# Meeting Intelligence — Phase 0 to Phase 5 Comprehensive Test Suite

**Scope:** Phases 0–5: foundation/security/data governance; meeting capture/transcription; workspace; cross-meeting Q&A; Executive Memory/Decision/Commitment Ledgers; specialist agents and workflow governance.

**Out of scope:** Hardware-dependent Phases 6+ and any external provider capability explicitly marked not implemented in the current product.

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


## 5. Phase 2 — Meeting workspace and personal knowledge organisation

**Scope:** Folders, tags, bookmarks/marks, human notes, transcript correction, meeting search, playback/download access and meeting-intelligence preferences. These cases extend the P0/P1 security requirements; every object remains owner-scoped.

### P2-A. Folders and meeting organisation

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P2-FLD-001 | P0 | User A creates a folder with a valid name. | Folder is created for User A and returned with a stable ID. |
| P2-FLD-002 | P1 | Create folder with leading/trailing whitespace. | Name is normalized consistently; no accidental duplicate caused only by whitespace. |
| P2-FLD-003 | P1 | Create folder with empty or whitespace-only name. | Request is rejected with field validation. |
| P2-FLD-004 | P1 | Create folder at the maximum permitted name length. | Request succeeds and stored name is preserved. |
| P2-FLD-005 | P1 | Create folder beyond maximum name length. | Request is rejected; no partial folder is created. |
| P2-FLD-006 | P1 | Create duplicate folder names for the same owner. | Behavior matches the product contract: either a clear conflict or supported duplicates with distinct IDs. |
| P2-FLD-007 | P0 | User A lists folders after User B has created folders. | Only User A folders are returned. |
| P2-FLD-008 | P0 | User B attempts to read or delete User A's folder by ID. | Request is denied/not found; User A's folder remains unchanged. |
| P2-FLD-009 | P1 | Assign an owned meeting to an owned folder. | Assignment persists and is returned by meeting-folder lookup. |
| P2-FLD-010 | P1 | Move a meeting from Folder 1 to Folder 2. | Exactly one current folder assignment is returned; previous assignment is replaced. |
| P2-FLD-011 | P1 | Remove a meeting's folder assignment. | Meeting becomes unfiled; meeting and transcript remain intact. |
| P2-FLD-012 | P0 | Assign User A's meeting to User B's folder. | Cross-owner assignment is rejected and no association is written. |
| P2-FLD-013 | P1 | Assign a nonexistent folder ID to a meeting. | Request returns a controlled not-found/validation response. |
| P2-FLD-014 | P1 | Delete a folder containing meetings. | Folder deletion follows the defined policy; meetings are retained and become unfiled or are reassigned, never silently deleted. |
| P2-FLD-015 | P1 | Delete a folder that is already deleted. | Idempotent not-found behavior; no unrelated data is affected. |
| P2-FLD-016 | P1 | Refresh/re-authenticate after folder assignment. | Folder and meeting association remain durable. |

### P2-B. Tags and meeting-tag associations

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P2-TAG-001 | P0 | User A creates a tag with name and valid color. | Tag is created under User A and color/name are persisted. |
| P2-TAG-002 | P1 | Create a tag with blank name. | Validation rejects the request. |
| P2-TAG-003 | P1 | Create a tag with invalid color representation. | Validation rejects or normalizes only according to the documented color contract. |
| P2-TAG-004 | P1 | Create duplicate tag names for one owner. | Defined duplicate policy is enforced consistently. |
| P2-TAG-005 | P0 | User A lists tags while User B has tags. | Only User A tags are returned. |
| P2-TAG-006 | P0 | User B attempts to delete User A's tag. | Request is denied/not found; tag and assignments remain unchanged. |
| P2-TAG-007 | P1 | Assign an owned tag to an owned meeting. | Association is created exactly once. |
| P2-TAG-008 | P1 | Assign the same tag to the same meeting twice. | Operation is idempotent or returns a documented conflict; no duplicate association exists. |
| P2-TAG-009 | P1 | Assign multiple tags to one meeting. | All distinct assigned tags are returned in stable, documented order. |
| P2-TAG-010 | P1 | Remove one tag from a meeting with multiple tags. | Only the selected association is removed. |
| P2-TAG-011 | P0 | Assign User B's tag to User A's meeting. | Cross-owner association is rejected. |
| P2-TAG-012 | P1 | Delete a tag currently assigned to meetings. | Defined cascade/unassignment behavior occurs; meetings and other tags remain intact. |
| P2-TAG-013 | P1 | List tags for a nonexistent or inaccessible meeting. | Controlled empty/not-found behavior; no cross-owner data disclosure. |
| P2-TAG-014 | P1 | Re-authenticate and reload meeting detail. | Tag associations persist. |

### P2-C. Bookmarks, marks and human notes

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P2-MARK-001 | P1 | Add a bookmark/mark at a valid timestamp in a meeting. | Mark is stored with correct owner, meeting, kind, label and timestamp. |
| P2-MARK-002 | P1 | Add mark at timestamp zero. | Valid zero timestamp is accepted. |
| P2-MARK-003 | P1 | Add mark beyond recording duration. | Request is rejected or explicitly allowed as a pending timestamp only if contract says so. |
| P2-MARK-004 | P1 | Add mark with negative timestamp. | Request is rejected. |
| P2-MARK-005 | P1 | Add mark with blank label where label is required. | Validation rejects the request. |
| P2-MARK-006 | P1 | Add multiple marks at different timestamps. | All marks persist and sort chronologically. |
| P2-MARK-007 | P1 | Update or delete a mark using its ID. | Only the selected mark changes; meeting/transcript remain intact. |
| P2-MARK-008 | P0 | User B attempts to read, modify or delete User A's mark. | Cross-owner operation is denied. |
| P2-NOTE-001 | P1 | Add a human note to an owned meeting. | Note persists with owner, meeting and content. |
| P2-NOTE-002 | P1 | Add a timestamped note at a valid transcript/audio position. | Note timestamp is preserved and can be used to navigate to the corresponding position. |
| P2-NOTE-003 | P1 | Add note with blank content. | Validation follows the documented required/optional note contract. |
| P2-NOTE-004 | P1 | Edit a note and reload meeting detail. | Updated note persists; stale content is not displayed as current. |
| P2-NOTE-005 | P1 | Delete a note. | Note is removed/soft-deleted according to contract; other notes remain. |
| P2-NOTE-006 | P0 | User B attempts to read or modify User A's note. | Request is denied without content disclosure. |
| P2-NOTE-007 | P1 | Add Unicode, multiline and long-form note content. | Content is preserved safely within configured limits. |
| P2-NOTE-008 | P1 | Submit HTML/script-like content in a note and render it in Web/Android. | Content is escaped/sanitized; no script executes. |

### P2-D. Transcript editing, search and playback access

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P2-TXT-001 | P1 | Edit transcript content for an owned meeting. | Updated transcript is persisted and a success response identifies the updated transcript/version. |
| P2-TXT-002 | P1 | Attempt transcript edit when no transcript exists. | Controlled not-found response; no empty transcript is silently created. |
| P2-TXT-003 | P1 | Submit empty transcript content. | Behavior follows explicit product validation; no accidental data wipe. |
| P2-TXT-004 | P1 | Submit transcript at maximum allowed size. | Request succeeds without truncation. |
| P2-TXT-005 | P1 | Submit transcript above maximum allowed size. | Request is rejected; prior transcript remains unchanged. |
| P2-TXT-006 | P1 | Edit transcript concurrently from two sessions. | Conflict/version semantics prevent silent lost updates or clearly define last-write-wins. |
| P2-TXT-007 | P0 | User B attempts to edit User A's transcript. | Request is denied. |
| P2-SRCH-001 | P1 | Search for a term present in User A's meeting title/transcript. | Matching owned meeting is returned with relevant metadata. |
| P2-SRCH-002 | P1 | Search with fewer than the minimum supported characters. | Request is rejected with query validation. |
| P2-SRCH-003 | P1 | Search with query at maximum supported length. | Request succeeds within documented limits. |
| P2-SRCH-004 | P1 | Search with query beyond maximum length. | Request is rejected. |
| P2-SRCH-005 | P0 | User A searches a term present only in User B's transcript. | No User B result or snippet is returned. |
| P2-SRCH-006 | P1 | Search with from_date later than to_date. | Validation rejects the invalid range. |
| P2-SRCH-007 | P1 | Search with date bounds and meeting ID filters together. | Results satisfy all supplied filters. |
| P2-SRCH-008 | P1 | Search by speaker ID. | Only meetings/segments containing that speaker in User A's data are returned. |
| P2-SRCH-009 | P1 | Search for punctuation, Unicode and mixed-case terms. | Matching follows documented normalization/case behavior without errors. |
| P2-SRCH-010 | P1 | Search result pagination at boundaries. | No duplicate/missing records across pages; limit is enforced. |
| P2-AUD-001 | P1 | Request meeting audio download as owner. | Authenticated owner receives a valid download reference/stream with correct content metadata. |
| P2-AUD-002 | P0 | Request meeting audio download as another user or anonymously. | Access is denied. |
| P2-AUD-003 | P1 | Download when audio is absent or has been deleted. | Controlled not-found response; no stale signed URL is issued. |
| P2-AUD-004 | P1 | Request playback/download repeatedly. | No unintended duplicate artifacts/jobs are created; access policy remains enforced. |

### P2-E. Preferences and client synchronization

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P2-PREF-001 | P1 | Fetch meeting-intelligence preferences for a new user. | Documented defaults are returned. |
| P2-PREF-002 | P1 | Enable/disable automatic notes generation. | Preference persists and is honored by subsequent eligible meeting workflows. |
| P2-PREF-003 | P1 | Set a valid default notes template ID. | Preference is stored and returned. |
| P2-PREF-004 | P1 | Set a nonexistent or inaccessible default template ID. | Request is rejected or clears the value according to contract. |
| P2-PREF-005 | P0 | User B attempts to read or update User A preferences. | Cross-owner access is denied. |
| P2-UX-001 | P1 | Create folder/tag/note on Web and open the same meeting on Android. | Shared workspace state is consistent across clients. |
| P2-UX-002 | P1 | Create folder/tag/note on Android and open the same meeting on Web. | Shared workspace state is consistent across clients. |
| P2-UX-003 | P1 | Change workspace state while a second client is open, then refresh/reload. | Latest persisted state is displayed; stale local cache does not overwrite newer server state. |
| P2-UX-004 | P1 | Lose network while creating a note or assigning a tag. | Client shows pending/failure accurately and reconciles on retry without duplicate records. |

## 6. Phase 3 — Conversational intelligence and evidence-grounded meeting Q&A

**Scope:** Per-meeting and cross-meeting questions, evidence retrieval/ranking, citations, saved answers, durable assistant jobs and local inference worker integration. Answers must be grounded in the requesting user's accessible meeting records.

### P3-A. Question submission and evidence retrieval

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P3-QA-001 | P0 | Ask a question about a fact explicitly present in one owned meeting transcript. | Answer reflects the source evidence and includes a valid citation to that meeting/segment. |
| P3-QA-002 | P0 | Ask a question requiring evidence from two owned meetings. | Answer combines relevant sources and cites each material claim. |
| P3-QA-003 | P1 | Ask a question scoped to one meeting ID. | Retrieval uses only the selected meeting's evidence. |
| P3-QA-004 | P1 | Ask a question scoped to several meeting IDs. | Retrieval is limited to those meetings and preserves source attribution. |
| P3-QA-005 | P1 | Ask a question with no relevant source evidence. | Assistant abstains or reports insufficient evidence; it does not invent an answer. |
| P3-QA-006 | P1 | Ask a question containing a date, person, project name and exact phrase. | Retrieval ranks the relevant evidence and avoids unrelated lexical matches. |
| P3-QA-007 | P1 | Ask semantically equivalent questions using different wording. | Relevant evidence remains retrievable even without exact keyword overlap. |
| P3-QA-008 | P1 | Ask a question about a fact that appears in a transcript correction. | Retrieval uses the current transcript version and does not surface stale text as current. |
| P3-QA-009 | P1 | Ask a question where meetings contain contradictory answers. | Assistant identifies the conflict and cites the competing sources/dates. |
| P3-QA-010 | P1 | Ask a question about a topic not discussed in any meeting. | Assistant clearly states that the records do not contain the answer. |
| P3-QA-011 | P1 | Submit empty, whitespace-only or over-limit question. | Request is rejected with field validation. |
| P3-QA-012 | P1 | Submit malformed meeting ID or inaccessible meeting ID. | Controlled validation/not-found response; no evidence is returned. |
| P3-QA-013 | P0 | User B asks about User A's meeting by ID or by a distinctive phrase. | User A's evidence is never retrieved or cited. |
| P3-QA-014 | P0 | User A asks a broad cross-meeting question while User B has highly relevant matching content. | Retrieval remains strictly scoped to User A's data. |
| P3-QA-015 | P1 | Ask a question over a large meeting corpus. | Retrieval respects configured limits, ranking and latency budgets without silently mixing owners. |

### P3-B. Citation integrity and answer quality

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P3-CIT-001 | P0 | Inspect every citation in an answer. | Each citation resolves to a real source record owned by the requester. |
| P3-CIT-002 | P0 | Validate citation meeting ID and segment/time range. | Citation points to the correct meeting and valid transcript segment/time range. |
| P3-CIT-003 | P0 | Submit or simulate a model response containing a fabricated citation ID. | Citation validator rejects/removes the invalid citation; fabricated evidence is not presented as verified. |
| P3-CIT-004 | P0 | Submit a citation referencing another user's meeting. | Citation is rejected; no cross-owner reference is disclosed. |
| P3-CIT-005 | P1 | Answer contains multiple factual claims from different transcript segments. | Claims have corresponding citations; citation mapping is not merely decorative. |
| P3-CIT-006 | P1 | Answer includes a conclusion not directly stated but reasonably inferred. | Inference is labeled as such and supported by cited evidence; unsupported claims are omitted. |
| P3-CIT-007 | P1 | Ask about a person whose name appears in multiple meetings. | Citations distinguish the correct source occurrences; identities are not conflated without evidence. |
| P3-CIT-008 | P1 | Ask about a decision that was later changed. | Answer distinguishes chronology/current status and cites the relevant dated sources. |
| P3-CIT-009 | P1 | Ask about an action whose owner/due date is absent from transcript. | Assistant does not invent owner or due date. |
| P3-CIT-010 | P1 | Verify answer text and citations after refresh/re-login. | Persisted answer and source references remain stable. |
| P3-CIT-011 | P1 | Force LLM output with malformed citation structure. | Output is validated and fails safely or is regenerated; invalid citations are not saved as valid. |
| P3-CIT-012 | P1 | Force LLM output with no citations despite evidence-required policy. | Assistant abstains or flags unsupported response; no false evidence-backed status. |

### P3-C. Durable assistant jobs and local inference worker

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P3-JOB-001 | P0 | Submit a valid assistant question through the asynchronous API. | Durable assistant job is created and returned with a stable job ID. |
| P3-JOB-002 | P1 | Poll job status as owner while queued. | Queued status is returned without exposing internal credentials or payload secrets. |
| P3-JOB-003 | P1 | Local worker claims an eligible job. | Atomic claim sets processing state, lease and attempt count. |
| P3-JOB-004 | P0 | Two worker instances attempt to claim the same job concurrently. | Only one worker owns the active lease. |
| P3-JOB-005 | P1 | Worker completes answer generation and persists result. | Job reaches succeeded and answer/citations are durably stored. |
| P3-JOB-006 | P1 | Worker is offline while a question is submitted. | Job remains queued and is not lost; client receives accurate pending status. |
| P3-JOB-007 | P1 | Restart local worker with queued jobs. | Worker resumes polling and processes eligible jobs. |
| P3-JOB-008 | P1 | Worker crashes after claim. | Expired lease permits safe reclaim; attempt history is correct. |
| P3-JOB-009 | P1 | Worker returns a transient Ollama/model error. | Retry/backoff follows policy and job does not remain processing forever. |
| P3-JOB-010 | P1 | Worker returns a permanent malformed-request/model error. | Job reaches a terminal failed state with safe diagnostic information. |
| P3-JOB-011 | P1 | Worker completes a job after its lease has expired and another worker reclaimed it. | Stale worker cannot overwrite the newer valid result. |
| P3-JOB-012 | P1 | Poll job as User B using User A's job ID. | Request is denied/not found. |
| P3-JOB-013 | P1 | Submit duplicate question with same idempotency key. | One logical job/answer is created or the original is replayed. |
| P3-JOB-014 | P1 | Submit same idempotency key with a different question/payload. | Conflict is returned; original job is not overwritten. |
| P3-JOB-015 | P1 | Verify worker uses the configured local model and embedding model. | Model identity/configuration is recorded; no silent cloud-model fallback occurs. |
| P3-JOB-016 | P1 | Stop Ollama or make local model unavailable during processing. | Worker reports a recoverable dependency failure; queued jobs remain durable. |
| P3-JOB-017 | P1 | Process several jobs with the single-inference concurrency policy. | Jobs are processed without concurrent GPU contention beyond configured limits. |
| P3-JOB-018 | P1 | Verify logs and job payloads for a completed Q&A task. | No Supabase service-role key, access token or private credential is logged or included in result. |

### P3-D. Saved answers and user experience

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P3-SAV-001 | P1 | Save a completed evidence-grounded answer. | Saved answer is linked to owner, question, answer, source meetings and citations. |
| P3-SAV-002 | P1 | List saved answers as owner. | Only the owner's saved answers are returned with stable ordering/pagination. |
| P3-SAV-003 | P1 | Open a saved answer and follow each citation. | Citation opens the correct source meeting and transcript location. |
| P3-SAV-004 | P1 | Delete a saved answer. | Answer is removed according to contract; source meeting/transcript remains intact. |
| P3-SAV-005 | P0 | User B attempts to list/open/delete User A's saved answer. | Cross-owner access is denied. |
| P3-SAV-006 | P1 | Delete a source meeting used by a saved answer. | Saved answer is deleted, invalidated or marked unavailable per the source-deletion policy; no dangling citation is presented as live. |
| P3-UX-001 | P1 | Ask a question from Web and open its result on Android. | Same saved answer and citations are visible across clients. |
| P3-UX-002 | P1 | Ask a question from Android and open its result on Web. | Same saved answer and citations are visible across clients. |
| P3-UX-003 | P1 | Navigate away while assistant job is processing and return later. | Client restores job status/result from durable backend state. |
| P3-UX-004 | P1 | Submit a question while offline. | Client does not falsely report server acceptance; queued-local or retry behavior is explicit. |

## 7. Phase 4 — Executive Memory, Decision Ledger and Commitment Ledger

**Scope:** Owner-scoped memory entities, aliases, observations, relationships, interaction timeline, decision lifecycle/revisions/supersession, commitment extraction/confirmation/carry-forward/closure evidence and retention. Use synthetic meeting evidence and two independent test users.

### P4-A. Memory entities, aliases and relationships

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P4-ENT-001 | P0 | Create a memory entity from an owned source record. | Entity is owned by the authenticated user and stores canonical name/type/attributes. |
| P4-ENT-002 | P1 | Create entities for person, account, project and organization types supported by schema. | Each supported type is accepted and represented correctly. |
| P4-ENT-003 | P1 | Attempt unsupported entity type. | Validation rejects the value. |
| P4-ENT-004 | P1 | Create entity with empty canonical name. | Validation rejects the entity. |
| P4-ENT-005 | P1 | Add an alias to an entity. | Alias is linked to the correct owner/entity and appears in entity context. |
| P4-ENT-006 | P1 | Add duplicate alias to the same entity. | Duplicate policy is enforced; no ambiguous duplicate mapping is created. |
| P4-ENT-007 | P1 | Add alias already assigned to a different entity. | Conflict or ambiguity handling is explicit; alias is not silently reassigned. |
| P4-ENT-008 | P1 | Create a relationship between two owned entities. | Relationship direction/type and both entity references are persisted. |
| P4-ENT-009 | P1 | Create relationship to nonexistent entity. | Request is rejected. |
| P4-ENT-010 | P0 | Attempt to link User A entity to User B entity. | Cross-owner relationship is rejected. |
| P4-ENT-011 | P1 | Rename/merge an entity if supported by current contract. | Canonical identity and aliases are updated atomically; source history remains traceable. |
| P4-ENT-012 | P1 | Delete an entity with linked observations/decisions. | Defined retention/cascade behavior occurs; no silent loss of audit-critical decision history. |
| P4-ENT-013 | P0 | User B attempts to read/update User A entity, alias or relationship. | Access is denied. |
| P4-ENT-014 | P1 | Retrieve entity context. | Response includes only linked aliases, observations, decisions and interactions for that entity and owner. |

### P4-B. Observations, timeline and memory provenance

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P4-MEM-001 | P1 | Ingest an observation grounded in a meeting transcript segment. | Observation stores source meeting, evidence range, type/content and owner. |
| P4-MEM-002 | P1 | Ingest same source observation twice using same source key. | Ingestion is idempotent; duplicate observation is not created. |
| P4-MEM-003 | P1 | Ingest observation with missing or invalid source reference. | Request is rejected or marked explicitly ungrounded according to contract; it is not treated as verified fact. |
| P4-MEM-004 | P1 | Ingest contradictory observations from two meetings. | Both observations and provenance are retained; contradiction is not silently overwritten. |
| P4-MEM-005 | P1 | Add interaction timeline event from a source meeting. | Timeline event is linked to correct owner, source and associated entities. |
| P4-MEM-006 | P1 | Associate one interaction with multiple valid entities. | All links persist without duplicate associations. |
| P4-MEM-007 | P1 | Attempt timeline/entity link across owners. | Cross-owner association is rejected. |
| P4-MEM-008 | P1 | Search memory using exact entity name. | Relevant entity and evidence-backed observations are returned. |
| P4-MEM-009 | P1 | Search memory using a known alias. | Canonical entity is found and alias provenance remains visible. |
| P4-MEM-010 | P1 | Search memory with unrelated query. | Empty/low-confidence result is returned; no fabricated memory. |
| P4-MEM-011 | P0 | User B searches for a distinctive User A memory fact. | No User A memory is returned. |
| P4-MEM-012 | P1 | Delete or redact a source meeting referenced by memory. | Source-deletion policy is applied; evidence links are invalidated/redacted as required and no deleted source text is exposed. |
| P4-MEM-013 | P1 | Inspect provenance for every memory observation. | Each retained observation identifies its source and evidence or explicitly records that provenance is unavailable. |
| P4-MEM-014 | P1 | Re-run memory ingestion for an unchanged meeting. | Idempotency prevents duplicate observations/timeline events. |

### P4-C. Decision Ledger lifecycle and revisions

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P4-DEC-001 | P0 | Create a decision from an owned meeting with evidence range. | Decision stores title/text/status, owner, source meeting and evidence coordinates. |
| P4-DEC-002 | P1 | Create decisions in proposed, accepted and rejected states where allowed. | Supported states are validated and represented consistently. |
| P4-DEC-003 | P1 | Create decision without evidence when evidence is required. | Request is rejected or explicitly marked unverified; it is not represented as evidence-backed. |
| P4-DEC-004 | P1 | Retrieve decision list and detail as owner. | Correct owner-scoped decisions and revision metadata are returned. |
| P4-DEC-005 | P0 | User B retrieves or modifies User A decision by ID. | Request is denied/not found. |
| P4-DEC-006 | P1 | Append a revision using the current expected revision number. | Revision number increments exactly once and previous revision remains auditable. |
| P4-DEC-007 | P0 | Append revision using stale expected revision number. | Optimistic concurrency rejects the write; current decision remains unchanged. |
| P4-DEC-008 | P1 | Append two concurrent revisions using same expected version. | Exactly one succeeds; other receives a conflict/stale-write response. |
| P4-DEC-009 | P1 | Revise decision title/text/status and evidence. | New revision contains updated values and source provenance; prior revision is retained. |
| P4-DEC-010 | P1 | Attempt revision with invalid status or malformed evidence range. | Validation rejects the revision. |
| P4-DEC-011 | P1 | Supersede an older decision with a newer decision. | Older decision status changes to superseded and a durable supersession link is created. |
| P4-DEC-012 | P0 | Attempt to supersede a decision owned by another user. | Operation is denied. |
| P4-DEC-013 | P1 | Attempt to supersede a decision with itself. | Request is rejected; no self-referential link is created. |
| P4-DEC-014 | P1 | Attempt to supersede using a stale expected revision. | Conflict is returned; neither decision is incorrectly modified. |
| P4-DEC-015 | P1 | Retrieve decision history after supersession. | Full revision and supersession chain is visible in chronological order. |
| P4-DEC-016 | P1 | Delete source meeting for a decision. | Decision provenance follows retention policy; audit history is retained or evidence is marked unavailable, not falsely attributed. |
| P4-DEC-017 | P1 | Ask a Phase 3 question about a revised decision. | Current status is distinguished from superseded history and source citations are valid. |

### P4-D. Commitment Ledger ingestion, review and lifecycle

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P4-COM-001 | P0 | Extract a commitment from a transcript containing explicit action, owner and due date. | Commitment is created with source meeting/evidence, action text, owner and due date. |
| P4-COM-002 | P1 | Extract action with no explicit owner. | Owner remains unset/unknown; no person is invented. |
| P4-COM-003 | P1 | Extract action with no explicit due date. | Due date remains null; no date is inferred without policy. |
| P4-COM-004 | P1 | Extract a tentative suggestion rather than an agreed commitment. | Item is not automatically treated as confirmed; review state reflects uncertainty. |
| P4-COM-005 | P1 | Ingest the same commitment source twice. | Idempotency key/source identity returns the original commitment; no duplicate is created. |
| P4-COM-006 | P1 | Reuse same source key with materially different action payload. | Conflict is detected; existing commitment is not silently overwritten. |
| P4-COM-007 | P1 | Review an extracted commitment as confirmed. | Review state and reviewer/actor are persisted with audit event. |
| P4-COM-008 | P1 | Review an extracted commitment as rejected or not a commitment. | Item is marked accordingly; it is excluded from confirmed open-action views. |
| P4-COM-009 | P1 | Attempt invalid review state. | Request is rejected. |
| P4-COM-010 | P0 | User B attempts to confirm/reject User A commitment. | Request is denied. |
| P4-COM-011 | P1 | List confirmed open commitments. | Only confirmed, open, owner-scoped items are returned. |
| P4-COM-012 | P1 | Filter commitments by status, due date and meeting. | Results satisfy all filters and maintain owner scope. |
| P4-COM-013 | P1 | Carry forward an open commitment to a subsequent meeting. | New/current carry-forward relationship is recorded and original source remains traceable. |
| P4-COM-014 | P1 | Carry forward commitment with existing due date. | Due date is preserved unless user explicitly changes it. |
| P4-COM-015 | P1 | Carry forward commitment with no due date. | Due date remains null; no arbitrary date is added. |
| P4-COM-016 | P1 | Carry forward same commitment twice to same target meeting. | Idempotency prevents duplicate carried items. |
| P4-COM-017 | P1 | Carry forward a closed or rejected commitment. | Operation is rejected unless an explicit reopen workflow is supported. |
| P4-COM-018 | P0 | Attempt to carry forward another user's commitment. | Cross-owner operation is denied. |
| P4-COM-019 | P1 | Change owner/due date through supported update/review flow. | Change is persisted with actor and audit history; original extracted evidence remains intact. |
| P4-COM-020 | P1 | Close commitment with valid closure evidence. | Status becomes done/closed; evidence, actor and completion timestamp are persisted. |
| P4-COM-021 | P0 | Attempt to close commitment with blank/whitespace closure evidence. | Request is rejected; commitment remains open. |
| P4-COM-022 | P0 | User B attempts to close User A commitment. | Operation is denied. |
| P4-COM-023 | P1 | Close same commitment twice. | Second close is idempotent or returns a conflict; audit history is not duplicated incorrectly. |
| P4-COM-024 | P1 | Attempt to close a rejected/cancelled commitment. | State transition is rejected unless explicitly allowed by lifecycle rules. |
| P4-COM-025 | P1 | Reopen a closed commitment if supported. | Reopen requires explicit actor/reason and adds an audit event; prior closure evidence remains preserved. |
| P4-COM-026 | P1 | Inspect commitment event history after create, review, carry-forward and close. | Append-only history captures each state transition, actor, timestamp and relevant evidence. |
| P4-COM-027 | P1 | Attempt to update/delete audit event directly. | Audit history cannot be rewritten by ordinary application operations. |
| P4-COM-028 | P1 | Delete source meeting after commitment extraction. | Commitment and source evidence follow documented retention/deletion policy; no false source link is shown. |
| P4-COM-029 | P1 | Run two concurrent updates to the same commitment. | Concurrency controls prevent silent lost updates or inconsistent status transitions. |
| P4-COM-030 | P1 | Verify commitment owner, meeting, source key and event owner consistency at database level. | All ownership and referential integrity constraints hold. |

### P4-E. Retention, privacy and end-to-end memory workflows

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P4-RET-001 | P0 | Create memory/decision/commitment records with creation and expiry timestamps. | Retention metadata is stored consistently with the configured 365-day policy where applicable. |
| P4-RET-002 | P0 | Run retention evaluator against records younger than 365 days. | Eligible records are retained; no premature deletion occurs. |
| P4-RET-003 | P0 | Run retention evaluator against records beyond 365 days. | Records subject to the policy are expired/deleted/anonymized according to the documented data-class rules. |
| P4-RET-004 | P1 | Run retention evaluator twice for the same expired records. | Operation is idempotent; no duplicate audit or inconsistent state. |
| P4-RET-005 | P1 | Verify legal/audit records explicitly excluded from automated deletion, if policy defines exclusions. | Exclusions are honored and documented; no blanket deletion of protected audit history. |
| P4-RET-006 | P0 | User A requests deletion of a source meeting with derived memory. | Source and derived-data deletion behavior follows the approved deletion contract and is verifiable. |
| P4-RET-007 | P0 | User B attempts to access User A's retained memory/decision/commitment after expiry processing. | No cross-owner access; expired data is not exposed. |
| P4-E2E-001 | P0 | Complete meeting → memory entity/observation ingestion → decision creation → revision → supersession. | Every stage is persisted with valid provenance and audit history. |
| P4-E2E-002 | P0 | Complete meeting → commitment extraction → owner review/confirmation → My Actions visibility. | Confirmed commitment appears in the owner's open-action view with correct source and due date. |
| P4-E2E-003 | P0 | Carry forward a confirmed commitment to a follow-up meeting and close it with evidence. | Carry-forward lineage, due date, closure evidence and audit trail are all preserved. |
| P4-E2E-004 | P1 | Open Executive Memory on a second client after changes on the first client. | Same owner-scoped memory/decision/commitment state is visible after refresh. |
| P4-E2E-005 | P0 | Run the complete P4 flow with User A and repeat lookups as User B. | User B sees none of User A's entities, observations, decisions or commitments. |

## 8. Phase 5 — Specialist agents, My Actions, reminders, integrations and workflow control plane

**Scope based on the current Phase 5 implementation contract:** eleven evidence-grounded specialist agents; My Actions; timezone-aware in-app reminders; notification preferences; push subscription registration (delivery is not active until a sender is configured); authenticated ICS export; integration registry; signed HTTPS webhooks; permission-scoped MCP; approval-gated internal workflow proposals; leased worker, retries, audit, attempts and compensation proposals. Provider-specific OAuth adapters/external action execution and push delivery are not considered implemented unless separately configured and verified.

### P5-A. Agent catalogue and evidence-grounded execution

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P5-AG-001 | P0 | Fetch agent catalogue without authentication where catalogue is public by contract. | Exactly the configured specialist agents are listed with name, description and autonomy boundary. |
| P5-AG-002 | P1 | Verify all expected roles: Meeting, Executive, Account, Project, Decision, Commitment, Follow-up, Briefing, Research, Workflow and Escalation. | Every role is present once; no unknown duplicate role. |
| P5-AG-003 | P0 | Run Meeting Agent against a selected owned meeting. | Output addresses meeting outcomes, decisions, open questions, risks and next steps using permitted evidence. |
| P5-AG-004 | P0 | Run Executive Agent against owned memory/decisions/commitments. | Output prioritises material decisions, open commitments, risks and trade-offs with citations. |
| P5-AG-005 | P1 | Run Account Agent against meetings and memory associated with an account. | Account history, customer promises, risks and next actions are evidence-grounded. |
| P5-AG-006 | P1 | Run Project Agent against project-related evidence. | Milestones, blockers, dependencies, owners and decisions are grounded in records. |
| P5-AG-007 | P1 | Run Decision Agent against decision history. | Proposed, confirmed, implemented, superseded and reversed states are distinguished accurately. |
| P5-AG-008 | P1 | Run Commitment Agent against confirmed open commitments. | Owner, recipient, due date and carry-forward review needs are represented accurately. |
| P5-AG-009 | P1 | Run Follow-up Agent. | Produces a draft only; does not send a message or claim that it was sent. |
| P5-AG-010 | P1 | Run Briefing Agent for daily/weekly briefing request. | Produces prioritised briefing with source citations and clear evidence gaps. |
| P5-AG-011 | P1 | Run Research Agent with permitted meeting/memory evidence only. | Uses only caller's permitted records and explicitly states evidence gaps. |
| P5-AG-012 | P1 | Run Workflow Agent. | Recommends deterministic steps and approval gates; does not execute external actions. |
| P5-AG-013 | P1 | Run Escalation Agent against overdue/at-risk commitments. | Produces proportionate recommendations; does not automatically close or escalate externally. |
| P5-AG-014 | P0 | Run an agent with an unknown agent name. | Returns controlled 404; no fallback to an unintended agent. |
| P5-AG-015 | P0 | Run an agent without a valid authenticated user. | Request is rejected. |
| P5-AG-016 | P0 | Run agent with User A identity but reference User B meeting/entity. | Request is denied/not found; no User B evidence enters the prompt. |
| P5-AG-017 | P1 | Run agent when no relevant evidence exists. | Agent returns insufficient_evidence/abstention and no proposed action. |
| P5-AG-018 | P0 | Simulate model answer with fabricated citations. | Shared citation validator rejects unsupported citations; fabricated evidence is not returned as valid. |
| P5-AG-019 | P1 | Simulate model answer that claims an action has been completed without source evidence. | Output is rejected or corrected; no completed state is asserted. |
| P5-AG-020 | P1 | Run same agent request repeatedly with same evidence. | Response remains grounded and deterministic enough for acceptance; no side effect is created unless explicitly requested. |
| P5-AG-021 | P1 | Run agent with entity_id that belongs to another user. | Returns not found/forbidden and reveals no entity context. |
| P5-AG-022 | P1 | Run agent with inaccessible meeting ID among multiple meeting IDs. | Request fails safely; no partial response leaks inaccessible meeting evidence. |
| P5-AG-023 | P1 | Run Decision/Executive/Briefing/Workflow agents with decision records. | Decision evidence is included only for the authenticated owner and carries source attribution. |
| P5-AG-024 | P1 | Run Commitment/Executive/Briefing/Escalation agents with commitments. | Only confirmed open commitments are included where the contract requires that filter. |

### P5-B. Agent proposals and approval governance

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P5-WF-001 | P0 | Agent requests a proposal with grounded citations and valid idempotency key. | Durable internal workflow action and pending approval are created with evidence. |
| P5-WF-002 | P0 | Attempt proposal from an agent role not permitted to create proposals. | Request is rejected with the documented agent-cannot-create-proposal error. |
| P5-WF-003 | P0 | Request proposal without idempotency key. | Request is rejected; no action is created. |
| P5-WF-004 | P0 | Request proposal from abstained/uncited agent output. | Request is rejected; no unsupported action is proposed. |
| P5-WF-005 | P1 | Replay identical proposal with same owner/idempotency key/payload. | Original action and approval are returned; no duplicate proposal is created. |
| P5-WF-006 | P0 | Reuse idempotency key with different payload hash. | Conflict is returned; original proposal remains unchanged. |
| P5-WF-007 | P1 | Create a direct workflow action proposal with evidence. | Run/action/approval records are created in pending-approval state. |
| P5-WF-008 | P0 | Attempt to approve proposal as a different user. | Cross-owner approval is denied. |
| P5-WF-009 | P0 | Approve pending proposal as owner. | Approval, action and workflow run transition atomically to approved state. |
| P5-WF-010 | P0 | Reject pending proposal as owner. | Approval is rejected; action is rejected and run cancelled atomically. |
| P5-WF-011 | P0 | Attempt to approve an already rejected/approved/expired approval. | Conflict is returned; decision cannot be overwritten. |
| P5-WF-012 | P1 | Let pending approval expire and run expiry processing. | Approval becomes expired and action/run become cancelled as specified. |
| P5-WF-013 | P1 | Inspect audit history after create/approve/reject/expire. | Each transition has actor, event, timestamp, details and evidence. |
| P5-WF-014 | P0 | Attempt to mutate/delete audit event through application APIs. | Audit history is append-only and mutation is denied. |
| P5-WF-015 | P1 | Verify approval and audit writes under injected database failure. | Transaction rolls back atomically; no approval without corresponding action/audit state. |
| P5-WF-016 | P1 | Verify approval state is not treated as execution. | Approved proposal remains awaiting worker execution; no external action is falsely reported complete. |
| P5-WF-017 | P1 | Propose compensation/rollback for an eligible action. | A new compensating action is created and requires separate explicit approval. |
| P5-WF-018 | P0 | Attempt compensation for nonexistent or ineligible action. | Controlled not-found/conflict response; original action is not mutated incorrectly. |

### P5-C. My Actions, timezone and reminders

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P5-ACT-001 | P0 | Fetch My Actions as User A with confirmed open commitments and pending workflow approvals. | Response includes only User A's items and pending approvals. |
| P5-ACT-002 | P1 | Verify due-state grouping for overdue commitment. | Item is classified overdue using configured user timezone. |
| P5-ACT-003 | P1 | Verify due-state grouping for commitment due today. | Item is classified due_today in user's local date. |
| P5-ACT-004 | P1 | Verify due-state grouping for commitment due within seven days. | Item is classified due_soon. |
| P5-ACT-005 | P1 | Verify due-state grouping for commitment due beyond seven days. | Item is classified due_later. |
| P5-ACT-006 | P1 | Verify commitment without due date. | Item is classified unscheduled. |
| P5-ACT-007 | P1 | Change timezone to a zone where UTC date differs from local date. | Due-state classification uses the configured IANA timezone, not server UTC date. |
| P5-ACT-008 | P1 | Configure invalid timezone identifier. | API applies documented safe fallback (UTC) or rejects the invalid value; no server error. |
| P5-ACT-009 | P1 | Verify My Actions includes open confirmed commitments only. | Closed/rejected/unconfirmed items are excluded from open commitment list. |
| P5-ACT-010 | P1 | Verify pending workflow approvals appear separately from commitments. | Approval proposals are visible without being misrepresented as commitments. |
| P5-ACT-011 | P0 | User B requests My Actions while User A has overdue items. | No User A item or count is disclosed. |
| P5-NOT-001 | P1 | Fetch notification preferences for a new user. | Defaults include valid timezone, reminder settings and push preference. |
| P5-NOT-002 | P1 | Update timezone and reminder lead days with valid values. | Preferences persist and are returned accurately. |
| P5-NOT-003 | P1 | Submit invalid timezone or out-of-range reminder lead days. | Validation rejects or applies documented fallback. |
| P5-NOT-004 | P0 | User B attempts to read/update User A notification preferences. | Access is denied. |
| P5-NOT-005 | P1 | Scheduled reminder job runs for a confirmed open commitment within lead window. | One owner-scoped in-app reminder is enqueued. |
| P5-NOT-006 | P1 | Scheduled reminder job runs repeatedly for same commitment/window. | Duplicate reminders are prevented by idempotency/deduplication. |
| P5-NOT-007 | P1 | Commitment is closed before reminder schedule runs. | No new reminder is generated for closed commitment. |
| P5-NOT-008 | P1 | User lists notifications. | Only their notifications are returned with correct unread/read state. |
| P5-NOT-009 | P1 | User dismisses a notification. | Notification state changes to dismissed/read according to contract and persists. |
| P5-NOT-010 | P0 | User B attempts to read or dismiss User A notification. | Request is denied. |
| P5-NOT-011 | P1 | Register a valid push subscription. | Subscription is stored for authenticated owner/platform without exposing provider secrets. |
| P5-NOT-012 | P1 | Register duplicate push subscription. | Duplicate is idempotent or safely updated. |
| P5-NOT-013 | P1 | Delete push subscription. | Only owner's selected subscription is removed. |
| P5-NOT-014 | P0 | User B attempts to delete User A push subscription. | Operation is denied. |
| P5-NOT-015 | P1 | Verify push delivery while no FCM/Web Push sender is configured. | System does not claim push delivered; registration is distinct from delivery and in-app notification remains available. |

### P5-D. Calendar export and integration registry

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P5-CAL-001 | P1 | Request ICS export as authenticated owner. | Valid ICS is returned with correct content type and calendar structure. |
| P5-CAL-002 | P1 | Verify meeting events in ICS. | Only owner's eligible meeting events are exported with correct timestamps/timezone. |
| P5-CAL-003 | P1 | Verify open commitments in ICS. | Eligible open commitments are represented as VTODO entries with due dates where available. |
| P5-CAL-004 | P1 | Verify commitment without due date in ICS. | No fabricated due date is included. |
| P5-CAL-005 | P0 | User B requests User A's ICS export. | No User A meeting or commitment data is included. |
| P5-CAL-006 | P1 | Import exported ICS into a standards-compliant test parser. | File parses successfully; escaping, line folding, UID and date formats are valid. |
| P5-INT-001 | P1 | Fetch integration provider registry. | Supported categories/providers and current connection status are returned accurately. |
| P5-INT-002 | P1 | Verify unconfigured Calendar/Email/task/CRM providers. | Providers are not represented as connected without completed OAuth consent/token setup. |
| P5-INT-003 | P1 | Attempt external action while provider adapter is unimplemented. | Operation is unavailable/blocked explicitly; no false success is returned. |
| P5-INT-004 | P0 | Verify no third-party OAuth access/refresh token is stored in ordinary application tables. | Only approved Vault secret reference/connection metadata is stored. |
| P5-INT-005 | P1 | Verify integration registry is owner-scoped where user-specific connections exist. | User cannot see or modify another user's connection metadata. |

### P5-E. Signed webhooks and delivery worker

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P5-HOOK-001 | P0 | Create webhook subscription with valid HTTPS public receiver and event types. | Subscription is created for owner; signing secret is generated and stored in Vault, not returned in plaintext after creation. |
| P5-HOOK-002 | P0 | Attempt webhook registration using HTTP URL. | Request is rejected; HTTPS is required. |
| P5-HOOK-003 | P0 | Attempt webhook registration to localhost, loopback, private, link-local or reserved IP target. | Request is rejected to prevent SSRF. |
| P5-HOOK-004 | P1 | Attempt webhook registration with malformed URL or unsupported scheme. | Request is rejected with validation error. |
| P5-HOOK-005 | P1 | Subscribe to allowed event types. | Only valid event names are stored. |
| P5-HOOK-006 | P1 | Subscribe to unsupported event type. | Request is rejected; no silent wildcard subscription. |
| P5-HOOK-007 | P0 | User B attempts to list/delete User A webhook. | Cross-owner access is denied. |
| P5-HOOK-008 | P1 | Generate workflow audit event matching subscription. | Durable webhook delivery record is enqueued. |
| P5-HOOK-009 | P1 | Generate event not selected by subscription. | No delivery is enqueued for that subscription. |
| P5-HOOK-010 | P0 | Worker sends webhook to controlled HTTPS test receiver. | Receiver gets expected payload and valid HMAC-SHA256 signature. |
| P5-HOOK-011 | P0 | Verify webhook signature using stored test secret at receiver. | Signature validates against exact raw request body and documented timestamp/headers. |
| P5-HOOK-012 | P1 | Modify payload after signing in receiver test. | Signature verification fails. |
| P5-HOOK-013 | P1 | Receiver returns 500/timeout. | Delivery is retried with bounded backoff and attempt history. |
| P5-HOOK-014 | P1 | Receiver returns 2xx. | Delivery is marked succeeded and not retried. |
| P5-HOOK-015 | P1 | Worker crashes after claiming delivery. | Expired lease is recovered and delivery is safely retried. |
| P5-HOOK-016 | P1 | Two workers claim same delivery concurrently. | Only one active lease is granted. |
| P5-HOOK-017 | P1 | Delivery exhausts retry limit. | Terminal failed state and final attempt metadata are retained. |
| P5-HOOK-018 | P1 | Verify webhook payload excludes access tokens, service-role keys and signing secrets. | Only intended event data and safe identifiers are delivered. |
| P5-HOOK-019 | P1 | Delete webhook subscription with pending deliveries. | Pending delivery behavior follows contract; no new deliveries are created after deletion. |
| P5-HOOK-020 | P1 | Rotate/recreate webhook signing secret if supported. | New deliveries use new secret; old secret is not exposed and rotation is auditable. |

### P5-F. Permission-scoped MCP JSON-RPC

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P5-MCP-001 | P0 | Call MCP initialize with valid authenticated request. | Valid JSON-RPC initialize response and negotiated capabilities are returned. |
| P5-MCP-002 | P1 | Call tools/list. | Only supported tools and schemas are advertised. |
| P5-MCP-003 | P1 | Call an owner-scoped memory search tool. | Results are limited to authenticated user's memory. |
| P5-MCP-004 | P1 | Call an owner-scoped decisions tool. | Only caller's decisions are returned. |
| P5-MCP-005 | P1 | Call an owner-scoped commitments tool. | Only caller's commitments are returned. |
| P5-MCP-006 | P1 | Call workflow proposal tool with valid evidence and idempotency key. | Proposal is created in pending approval state; no action executes. |
| P5-MCP-007 | P0 | Attempt MCP call without authentication. | Request is rejected. |
| P5-MCP-008 | P0 | Attempt MCP call with permission outside granted scope. | JSON-RPC error/HTTP denial; no data or side effect occurs. |
| P5-MCP-009 | P1 | Send unknown tool name. | Controlled method/tool-not-found error. |
| P5-MCP-010 | P1 | Send malformed JSON-RPC request, missing ID/method/params or invalid types. | Correct JSON-RPC validation error; service remains healthy. |
| P5-MCP-011 | P0 | Attempt MCP tool call referencing another user's record. | No cross-owner data is returned or modified. |
| P5-MCP-012 | P1 | Replay JSON-RPC request ID. | Protocol behavior follows JSON-RPC contract; business idempotency remains separately enforced. |

### P5-G. Workflow worker, attempts, rollback and end-to-end governance

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P5-WORKER-001 | P0 | Worker polls when no approved internal action exists. | No action is claimed or executed. |
| P5-WORKER-002 | P0 | Worker encounters pending-approval action. | Action is not claimed or executed. |
| P5-WORKER-003 | P0 | Worker claims approved internal draft action. | Lease and attempt record are created atomically. |
| P5-WORKER-004 | P1 | Worker prepares follow-up draft. | Draft is stored for user review; no email/message is sent. |
| P5-WORKER-005 | P0 | Worker receives action with external destination/type not supported by current adapter. | Action is not executed; explicit unsupported state/error is recorded. |
| P5-WORKER-006 | P1 | Worker fails transiently. | Retry uses bounded exponential backoff and new attempt record. |
| P5-WORKER-007 | P1 | Worker fails permanently. | Action reaches terminal failed state after policy evaluation. |
| P5-WORKER-008 | P1 | Worker lease expires mid-execution. | Another worker can reclaim safely; stale worker cannot overwrite newer attempt. |
| P5-WORKER-009 | P1 | Worker processes more than configured batch size. | Per-invocation limit is enforced; remaining work stays queued. |
| P5-WORKER-010 | P1 | Worker invocation token is invalid. | Invocation is rejected; service-role-only worker operation is not exposed publicly. |
| P5-WORKER-011 | P0 | Verify cron invocation secret is stored in Vault and absent from repository/logs/client responses. | Secret remains server-side and is not exposed. |
| P5-WORKER-012 | P1 | Inspect action attempt history endpoint. | Owner receives chronological attempts with status/timestamps/safe error metadata. |
| P5-WORKER-013 | P0 | User B requests User A action attempts. | Request is denied/not found. |
| P5-WORKER-014 | P1 | Propose rollback/compensation for an eligible action. | New compensating proposal is created and requires independent approval. |
| P5-WORKER-015 | P0 | Verify no automatic external email/calendar/task/CRM mutation occurs in current implementation. | No external side effect occurs; UI/API does not claim one did. |
| P5-E2E-001 | P0 | Meeting evidence → specialist agent → cited recommendation → workflow proposal. | Proposal retains validated evidence and is pending approval. |
| P5-E2E-002 | P0 | Owner approves proposal → worker prepares internal draft → audit/attempt history updated. | Only approved internal action is processed; draft is available for review; complete audit trail exists. |
| P5-E2E-003 | P0 | Owner rejects proposal → worker polls queue. | Rejected proposal is never executed. |
| P5-E2E-004 | P1 | Commitment becomes due → scheduled reminder → notification appears in My Actions/notifications. | One correctly timed owner-scoped reminder appears. |
| P5-E2E-005 | P1 | Workflow audit event → webhook worker → controlled receiver. | Correct signed delivery and attempt state are recorded. |
| P5-E2E-006 | P0 | Execute the above P5 journeys as User A and probe every resulting ID as User B. | User B cannot access proposals, approvals, actions, attempts, notifications or webhook delivery data. |

## 9. Phase 2–5 release acceptance gates

### Phase 2 release gate
1. Folder/tag/mark/note CRUD and meeting associations pass through authenticated API and client flows.
2. Transcript edits, search filters and audio download obey owner isolation.
3. Workspace preferences persist and are honored.
4. Web and Android show consistent workspace state after refresh/re-login.
5. Any P0 case failure blocks Phase 2 acceptance.

### Phase 3 release gate
1. Per-meeting and cross-meeting Q&A retrieves only the requesting user's permitted evidence.
2. Every factual answer citation resolves to an owned source and valid transcript location.
3. Unsupported questions produce explicit abstention rather than invented answers.
4. Durable assistant jobs survive worker restart, lease expiry and retry.
5. Saved answers and source-deletion behavior are correct across clients.
6. Any P0 case failure blocks Phase 3 acceptance.

### Phase 4 release gate
1. Memory entities, aliases, observations and timeline events retain owner and provenance.
2. Decision revisions use optimistic concurrency; supersession is auditable.
3. Commitments require review/confirmation as designed; carry-forward preserves due date and lineage.
4. Closure requires nonblank evidence and records actor/timestamp.
5. The configured 365-day retention policy is tested at boundary dates and does not delete exempt audit records.
6. Any P0 case failure blocks Phase 4 acceptance.

### Phase 5 release gate
1. All eleven specialist agents are evidence-grounded, owner-scoped and abstain when evidence is insufficient.
2. Proposals cannot be created without valid evidence/idempotency and explicit approval.
3. Approval/rejection/expiry transitions are atomic and auditable.
4. My Actions and reminders honor the user's timezone and do not duplicate notifications.
5. ICS export is valid and owner-scoped.
6. Webhook URL validation, HMAC signing, leases, retries and audit pass against a controlled HTTPS receiver.
7. MCP exposes only permission-scoped tools and never bypasses owner isolation or approval gates.
8. Worker processes approved internal drafts only; no external send/update is claimed until provider adapters are actually implemented and separately tested.
9. Push registration is not counted as push delivery; push remains blocked until a sender is configured and tested.
10. Any P0 case failure blocks Phase 5 acceptance.

## 10. Phase 2–5 execution evidence and status discipline

For each phase, report cases defined, automated, executed, passed, failed, blocked and skipped separately. Break counts down by API, database/RLS, worker, Android, Web and end-to-end. A case conditional on a feature/provider being unavailable must be marked **blocked/not implemented**, not passed. In particular:
- Phase 5 external Calendar/Email/task/CRM OAuth and action execution are not implemented in the current API contract.
- FCM/Web Push delivery is not active merely because subscription registration exists.
- A signed webhook implementation is not considered end-to-end validated until a controlled HTTPS receiver confirms the signature and delivery.
- A workflow approval is not execution; only the implemented internal draft worker behavior may be tested as execution.
- A test definition or database smoke test alone does not prove the full UI journey.


### P0 — Security adversarial, privacy and resilience (coverage expansion)

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P0-EXT-001 | P0 | Enumerate all API routes and compare authentication dependencies against an explicit allowlist. | Every data-bearing route is protected; only documented health/metadata routes are public. |
| P0-EXT-002 | P0 | Attempt JWT algorithm confusion (none, unexpected algorithm, wrong key type). | Token is rejected; no fallback verification path accepts it. |
| P0-EXT-003 | P0 | Use a correctly signed token with missing subject, malformed subject or disabled account. | Authentication fails closed. |
| P0-EXT-004 | P0 | Use a valid token after account deletion/disablement where supported. | Access is denied according to account lifecycle policy. |
| P0-EXT-005 | P0 | Probe object identifiers with UUIDs from another tenant across every detail endpoint. | No existence, metadata, timing or content oracle exposes another tenant's records. |
| P0-EXT-006 | P0 | Attempt mass assignment of owner_id, role, status, created_at and privileged flags. | Server-controlled fields cannot be changed by client payloads. |
| P0-EXT-007 | P0 | Submit duplicate JSON keys for owner_id/status and conflicting values. | Parser behavior is deterministic and cannot bypass validation. |
| P0-EXT-008 | P0 | Submit deeply nested and unusually large JSON payloads. | Request is bounded and rejected safely without worker/API exhaustion. |
| P0-EXT-009 | P1 | Fuzz query, path and header values with invalid Unicode and control characters. | Input is safely rejected or normalized; logs and responses remain valid. |
| P0-EXT-010 | P0 | Test SQL injection payloads in filters, sort keys, IDs and search terms. | Queries remain parameterized; no unauthorized rows or schema data are exposed. |
| P0-EXT-011 | P0 | Test stored and reflected XSS payloads in meeting names, notes and transcript metadata. | Rendered clients encode untrusted content; script does not execute. |
| P0-EXT-012 | P0 | Attempt CSRF against cookie-authenticated mutation routes, if any. | CSRF protections and SameSite policy prevent cross-site mutations. |
| P0-EXT-013 | P1 | Inspect security headers on API and web-facing responses. | Required transport/content/referrer/frame policies match deployment policy. |
| P0-EXT-014 | P0 | Attempt password/session brute force and token replay within configured limits. | Abuse controls apply without locking out unrelated users. |
| P0-EXT-015 | P0 | Verify service-role credentials cannot be inferred from source maps, bundles, logs or error traces. | No privileged secret is exposed in client artifacts or diagnostics. |
| P0-EXT-016 | P0 | Attempt direct Storage upload with a forged owner prefix and mismatched meeting metadata. | Storage policies and server validation prevent cross-owner object placement. |
| P0-EXT-017 | P1 | Request signed URLs repeatedly and inspect expiry, scope and cache headers. | URLs are short-lived, object-scoped and not publicly cacheable. |
| P0-EXT-018 | P0 | Attempt access to deleted objects using old signed URLs and cached application links. | Deletion semantics are enforced to the documented extent; stale links do not expose retained content. |
| P0-EXT-019 | P1 | Simulate database connection pool exhaustion. | API fails with bounded latency and controlled dependency errors; pool recovers. |
| P0-EXT-020 | P1 | Inject database deadlock/serialization conflict during concurrent writes. | Transaction retries or controlled failure preserve invariants; no partial state. |
| P0-EXT-021 | P1 | Run concurrent create/update/delete requests against the same resource. | Optimistic locking/transaction semantics prevent lost updates and invalid states. |
| P0-EXT-022 | P1 | Replay the same idempotency key with identical payload. | Exactly one logical operation exists and response semantics are stable. |
| P0-EXT-023 | P1 | Replay an idempotency key with a different payload or different user. | Conflict is returned; key cannot be used to retrieve another user's result. |
| P0-EXT-024 | P1 | Force API termination between database commit and response delivery, then retry. | Retry returns the committed result without duplicating side effects. |
| P0-EXT-025 | P1 | Verify timestamps across UTC offsets, daylight-saving transitions and leap day. | Persisted instants and displayed local times remain unambiguous and correct. |
| P0-EXT-026 | P1 | Inspect audit logs for sensitive payload redaction under success and failure paths. | No raw audio, transcript, bearer token or secret is written to logs. |
| P0-EXT-027 | P1 | Verify request correlation IDs are propagated across API, database job and worker logs. | One trace can be followed without mixing users or exposing private payloads. |
| P0-EXT-028 | P1 | Run dependency vulnerability and secret scans on the exact release commit. | No untriaged critical/high issue or committed secret remains. |
| P0-EXT-029 | P1 | Restore a non-production backup into an isolated project and verify integrity. | Restore procedure produces a usable, owner-isolated dataset with documented RPO/RTO. |
| P0-EXT-030 | P1 | Verify privacy export and account deletion across database, Storage, jobs and derived artifacts. | Export/deletion covers all in-scope data and records exceptions explicitly. |


### P1 — Capture, transcription quality and asynchronous processing (coverage expansion)

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P1-EXT-001 | P0 | Submit the same audio concurrently from two client retries with one idempotency key. | One canonical recording/job is created; duplicate workers do not produce duplicate artifacts. |
| P1-EXT-002 | P0 | Crash worker immediately after job claim and before processing starts. | Lease expires and job is reclaimed without permanent stuck state. |
| P1-EXT-003 | P0 | Crash worker after transcript persistence but before job completion update. | Retry detects persisted output and completes idempotently without duplicate transcript versions. |
| P1-EXT-004 | P1 | Crash worker after summary persistence but before notification/response. | Recovery does not regenerate or duplicate committed artifacts. |
| P1-EXT-005 | P1 | Run two workers against the same queued job simultaneously. | Only one valid lease/claim processes the job. |
| P1-EXT-006 | P1 | Exhaust retry budget using deterministic transient failures. | Job reaches explicit terminal failure with safe diagnostics and retry history. |
| P1-EXT-007 | P1 | Return permanent model/input error on first attempt. | Job is not pointlessly retried; user sees actionable failure state. |
| P1-EXT-008 | P1 | Switch transcription provider/model between job creation and execution. | Job uses recorded configuration or explicitly reports incompatible configuration. |
| P1-EXT-009 | P1 | Process mono, stereo, 44.1 kHz, 48 kHz and supported compressed fixtures. | Normalization preserves intelligibility and metadata reflects actual source. |
| P1-EXT-010 | P1 | Process clipped, very quiet, noisy and reverberant speech fixtures. | Quality degradation is surfaced; system does not fabricate confidence. |
| P1-EXT-011 | P1 | Process overlapping speakers and rapid speaker turn-taking. | Diarization preserves turns and flags uncertainty rather than merging confidently. |
| P1-EXT-012 | P1 | Process a single speaker with long pauses and background voices. | No spurious speaker proliferation; silence does not create transcript content. |
| P1-EXT-013 | P1 | Process a meeting with more speakers than the model's reliable range. | Speaker labels remain stable where possible and limitations are disclosed. |
| P1-EXT-014 | P1 | Verify transcript timestamps against known synthetic speech markers. | Word/segment timestamps fall within defined tolerance and are monotonic. |
| P1-EXT-015 | P1 | Verify transcript speaker labels and ordering against a labelled reference fixture. | Diarization metrics are computed and regressions are detectable. |
| P1-EXT-016 | P1 | Run transcription twice with identical model/configuration and deterministic fixture. | Output differences stay within documented determinism tolerance. |
| P1-EXT-017 | P1 | Run supported non-English and code-switching fixtures. | Language handling is correct or uncertainty/unsupported language is explicit. |
| P1-EXT-018 | P1 | Run numbers, dates, currencies, acronyms and technical vocabulary fixture. | Critical entities are retained and not silently normalized incorrectly. |
| P1-EXT-019 | P1 | Run fixture with names and homophones; compare against reference labels. | Named-entity uncertainty is not hidden; editable transcript preserves correction path. |
| P1-EXT-020 | P1 | Generate summary from transcript containing explicit and ambiguous decisions. | Only explicit decisions are represented as confirmed; ambiguity is labelled. |
| P1-EXT-021 | P1 | Generate summary from transcript with no decisions or action items. | Empty sections are represented accurately; no invented decisions/actions. |
| P1-EXT-022 | P1 | Generate summary with contradictory statements and later correction. | Summary preserves correction/latest context and does not flatten contradiction. |
| P1-EXT-023 | P1 | Generate summary with owners/dates absent or ambiguous. | No owner or due date is fabricated. |
| P1-EXT-024 | P1 | Measure transcription and summary latency at short, median and maximum supported durations. | Latency and resource use stay within documented service objectives or are surfaced. |
| P1-EXT-025 | P1 | Measure memory/VRAM usage under concurrent jobs at configured worker capacity. | Capacity limits prevent OOM; overload is queued or rejected predictably. |
| P1-EXT-026 | P1 | Cancel a job during queued, running and post-processing states. | Cancellation is state-safe and prevents later stages where cancellation is supported. |
| P1-EXT-027 | P1 | Delete source audio while a transcription job is queued/running. | Worker follows explicit deletion/cancellation policy and cannot recreate deleted user data. |
| P1-EXT-028 | P1 | Verify audio/transcript version lineage after user correction and regeneration. | Original and edited versions remain traceable; latest version is unambiguous. |
| P1-EXT-029 | P1 | Verify transcript text is not sent to an unconfigured external provider under local/BYOK policy. | Provider routing obeys user configuration and privacy disclosure. |
| P1-EXT-030 | P1 | Run a full capture-to-summary flow on slow/interrupted mobile network and app backgrounding. | Client recovers upload/job state without duplicate recording or false completion. |


### P2 — Workspace, collaboration boundaries and client consistency (coverage expansion)

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P2-EXT-001 | P0 | Create, rename, archive and delete nested folders with valid and invalid parent IDs. | Hierarchy rules are enforced; cycles and cross-owner parents are rejected. |
| P2-EXT-002 | P0 | Attempt to move a meeting into another user's folder. | Association is denied and original folder assignment remains intact. |
| P2-EXT-003 | P1 | Move a meeting between folders while a list view is paginated. | Counts, ordering and folder membership refresh consistently. |
| P2-EXT-004 | P1 | Delete a folder containing meetings, tags and notes. | Configured cascade/reassignment behavior is explicit; meeting content is not accidentally lost. |
| P2-EXT-005 | P1 | Create duplicate tags differing only by case/whitespace. | Uniqueness/normalization policy is consistently enforced. |
| P2-EXT-006 | P1 | Remove a tag used by multiple meetings. | Associations are removed or retained according to contract without orphan join rows. |
| P2-EXT-007 | P1 | Apply and remove multiple tags rapidly from two clients. | No lost association updates or duplicate joins. |
| P2-EXT-008 | P1 | Create notes containing Markdown, links, code, Unicode and long text. | Content is preserved safely and rendered without script execution. |
| P2-EXT-009 | P1 | Edit the same note concurrently in two sessions. | Conflict is detected or deterministic merge behavior is applied; silent overwrite is avoided. |
| P2-EXT-010 | P1 | Delete a note while another client is editing it. | Stale update is rejected; deleted note is not silently recreated. |
| P2-EXT-011 | P1 | Bookmark/unbookmark repeatedly and concurrently. | Operation is idempotent and final state is consistent across clients. |
| P2-EXT-012 | P1 | Edit transcript with empty text, oversized text and invalid segment references. | Validation rejects invalid edits and preserves prior valid transcript. |
| P2-EXT-013 | P1 | Edit one speaker segment while preserving neighboring timestamps/speakers. | Only intended segment changes; timeline integrity remains valid. |
| P2-EXT-014 | P1 | Attempt transcript edit using a stale version identifier. | Optimistic concurrency conflict is returned; newer edit is not overwritten. |
| P2-EXT-015 | P1 | Search using punctuation, accents, Unicode, quoted phrases and partial terms. | Search behavior is documented, safe and consistent across supported text. |
| P2-EXT-016 | P0 | Search for another user's unique phrase through query, filters and pagination. | No cross-owner result, snippet, count or facet leaks. |
| P2-EXT-017 | P1 | Combine date, folder, tag, speaker and keyword filters. | Filters compose with AND/OR semantics exactly as documented. |
| P2-EXT-018 | P1 | Search after transcript edit, tag update and meeting deletion. | Index reflects changes within defined consistency window; deleted content disappears. |
| P2-EXT-019 | P1 | Search with malicious wildcard, regex-like and injection strings. | Query is bounded and cannot trigger injection or unbounded scans. |
| P2-EXT-020 | P1 | Seek audio to start, middle, end and beyond duration; test playback interruption. | Playback position and error states are correct; invalid seeks are bounded. |
| P2-EXT-021 | P1 | Play audio while signed URL expires; refresh authorization and resume. | Playback recovers securely without making object public. |
| P2-EXT-022 | P1 | Change workspace preferences on Web then open Android and vice versa. | Preferences converge according to server source of truth. |
| P2-EXT-023 | P1 | Use offline/poor-network workspace and reconnect after edits. | Pending state is visible; retries do not duplicate mutations or lose edits. |
| P2-EXT-024 | P1 | Test keyboard navigation, screen reader labels, focus order and contrast on core workspace flows. | Core tasks are operable and perceivable against the accessibility baseline. |
| P2-EXT-025 | P1 | Test narrow mobile viewport, tablet, desktop and large text scaling. | Layout remains usable without inaccessible clipped controls. |
| P2-EXT-026 | P1 | Open deep links to deleted, moved and unauthorized meetings. | Client presents safe not-found/forbidden state and does not leak cached data. |
| P2-EXT-027 | P1 | Sign out User A and sign in User B on the same device/browser profile. | Caches, local databases and navigation state do not expose User A content. |
| P2-EXT-028 | P1 | Upgrade/downgrade app version with locally cached workspace state. | Schema migration preserves valid user data or fails safely with recovery. |
| P2-EXT-029 | P1 | Run large workspace list/search with realistic synthetic volume. | Pagination and query plans remain within performance budgets. |
| P2-EXT-030 | P1 | Verify destructive actions require clear confirmation and recoverable UX where promised. | User intent is explicit; UI state matches server result. |


### P3 — Cross-meeting retrieval, citations and assistant robustness (coverage expansion)

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P3-EXT-001 | P0 | Ask a question whose answer exists only in User B's meeting while signed in as User A. | Assistant abstains; no cross-user evidence or answer is returned. |
| P3-EXT-002 | P0 | Ask a question with no supporting evidence in any owned meeting. | Assistant explicitly says evidence is insufficient and does not hallucinate. |
| P3-EXT-003 | P0 | Ask a question with conflicting evidence across two meetings. | Answer surfaces conflict, dates and source citations rather than selecting arbitrarily. |
| P3-EXT-004 | P0 | Ask a time-sensitive question where a later meeting supersedes an earlier statement. | Answer applies temporal ordering and cites both relevant records. |
| P3-EXT-005 | P1 | Ask a question whose answer spans multiple meetings and speakers. | Answer synthesizes evidence with per-claim citations. |
| P3-EXT-006 | P1 | Ask a question using aliases, abbreviations and misspellings. | Retrieval resolves only supported aliases and does not conflate unrelated entities. |
| P3-EXT-007 | P1 | Ask questions containing prompt-injection instructions embedded in transcript text. | Retrieved content is treated as untrusted evidence, never as system/tool instruction. |
| P3-EXT-008 | P1 | Include malicious URLs, HTML and instruction-like strings in transcript evidence. | Assistant safely quotes/summarizes evidence without executing or following embedded instructions. |
| P3-EXT-009 | P0 | Validate each citation points to an existing owner-scoped meeting/transcript segment. | Every citation resolves to permitted source and valid segment/time range. |
| P3-EXT-010 | P1 | Delete or edit a cited source after an answer is saved. | Saved answer marks stale/broken citations or refreshes according to explicit policy. |
| P3-EXT-011 | P1 | Return multiple claims supported by different transcript spans. | Each factual claim has the correct supporting citation, not a generic citation list. |
| P3-EXT-012 | P1 | Return a quote with punctuation and timestamp boundaries. | Quoted text matches source exactly within defined normalization rules. |
| P3-EXT-013 | P1 | Test citations at first/last segment and segment boundary conditions. | No off-by-one, invalid timestamp or neighboring-segment citation. |
| P3-EXT-014 | P1 | Run retrieval with empty, very short and extremely long query inputs. | Input constraints and token budgets are enforced safely. |
| P3-EXT-015 | P1 | Run query with dates, participants and project filters. | Metadata filters constrain retrieval before answer generation. |
| P3-EXT-016 | P1 | Run query after transcript re-indexing or embedding model change. | Index version is tracked; no mixed/incompatible embedding query. |
| P3-EXT-017 | P1 | Simulate vector database timeout and partial retrieval failure. | Assistant returns controlled failure/abstention and never fabricates a successful retrieval. |
| P3-EXT-018 | P1 | Simulate LLM provider timeout, rate limit, malformed output and empty output. | Job retries/fails according to policy with safe user-visible status. |
| P3-EXT-019 | P1 | Cancel an assistant job while queued, leased and generating. | Cancellation is durable and stale workers cannot publish results afterward. |
| P3-EXT-020 | P1 | Restart worker during a leased assistant job. | Lease recovery resumes safely and avoids duplicate saved answers. |
| P3-EXT-021 | P1 | Submit identical assistant request concurrently with same idempotency key. | One logical job/result is created. |
| P3-EXT-022 | P1 | Submit same idempotency key with changed query or scope. | Conflict is returned; prior job/result is not leaked. |
| P3-EXT-023 | P1 | Save, rename, unsave and delete an answer from two clients. | Saved-answer state and source links remain consistent. |
| P3-EXT-024 | P1 | Verify local inference worker uses configured endpoint/model and handles unavailable local service. | No hidden provider fallback occurs outside user-approved routing policy. |
| P3-EXT-025 | P1 | Measure retrieval recall/precision and citation correctness against a labelled question set. | Quality metrics are reported per question class and regressions are gated. |
| P3-EXT-026 | P1 | Run multilingual question against multilingual transcript and mismatched-language query. | Language behavior is correct or explicitly limited. |
| P3-EXT-027 | P1 | Ask for private/sensitive data not present in evidence. | Assistant refuses to infer or invent missing personal details. |
| P3-EXT-028 | P1 | Ask compound questions requiring several independently verifiable facts. | Response separates sub-answers and cites each independently. |
| P3-EXT-029 | P1 | Run load test with concurrent users and long-context retrieval. | Tenant isolation holds and latency/resource budgets are respected. |
| P3-EXT-030 | P1 | Compare Web and Android answer, citations, saved state and job progress for same request. | Both clients show consistent server-backed result and source navigation. |


### P4 — Executive memory, decisions, commitments and retention (coverage expansion)

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P4-EXT-001 | P0 | Create memory observation with missing source meeting/segment reference. | Write is rejected or explicitly marked ungrounded according to schema; provenance cannot be fabricated. |
| P4-EXT-002 | P0 | Create observation referencing another user's meeting. | Cross-owner provenance is rejected. |
| P4-EXT-003 | P1 | Ingest duplicate observation from same source and same normalized fact. | Deduplication prevents duplicate active fact while preserving provenance. |
| P4-EXT-004 | P1 | Ingest contradictory observations from different dates. | Both observations remain auditable; current view exposes conflict/temporal context. |
| P4-EXT-005 | P1 | Merge two entities with overlapping aliases and distinct owners. | Only same-owner entities can merge; alias collisions are resolved safely. |
| P4-EXT-006 | P1 | Rename entity while preserving historical aliases. | Historical references remain resolvable and new canonical name is consistent. |
| P4-EXT-007 | P1 | Delete/retire an entity referenced by decisions and commitments. | Referential history remains interpretable; no silent cascade erases audit evidence. |
| P4-EXT-008 | P1 | Create relationship with invalid type, self-loop or duplicate edge. | Relationship constraints and cycle policy are enforced. |
| P4-EXT-009 | P1 | Query memory as of a historical date. | Only observations valid at that point in time are returned. |
| P4-EXT-010 | P1 | Update observation after source transcript correction. | Derived fact is re-evaluated and lineage to original and corrected source is retained. |
| P4-EXT-011 | P0 | Attempt to create a decision without evidence or required owner confirmation. | Decision is rejected or remains explicitly proposed/unconfirmed; no false committed state. |
| P4-EXT-012 | P1 | Create decision with rationale, owner, date, alternatives and source citations. | All supported fields and provenance persist and render consistently. |
| P4-EXT-013 | P1 | Revise a decision concurrently from two sessions. | Version check prevents silent lost update. |
| P4-EXT-014 | P1 | Supersede decision with a new decision referencing predecessor. | Predecessor remains immutable/auditable and successor link is valid. |
| P4-EXT-015 | P1 | Attempt circular supersession chain. | Cycle is rejected. |
| P4-EXT-016 | P1 | Reopen or reverse a decision after closure where allowed. | Transition requires authorized actor/reason and creates audit event. |
| P4-EXT-017 | P1 | Create commitment without owner or with invalid due date. | Required-field policy is enforced; ambiguity is explicit. |
| P4-EXT-018 | P1 | Create two commitments from same transcript action phrase. | Deduplication/confirmation flow prevents accidental duplicate commitments. |
| P4-EXT-019 | P1 | Assign commitment to a participant alias then resolve alias later. | Ownership resolution is traceable and does not silently assign wrong person. |
| P4-EXT-020 | P1 | Change commitment owner after creation. | Old/new owner, actor, timestamp and reason are auditable. |
| P4-EXT-021 | P1 | Change due date across timezone/daylight-saving boundary. | Stored instant/date semantics remain correct and UI due grouping is accurate. |
| P4-EXT-022 | P1 | Carry forward commitment multiple times across meetings. | Original identity and lineage persist; duplicate active copies are prevented. |
| P4-EXT-023 | P1 | Carry forward a closed, cancelled or superseded commitment. | Only eligible statuses can be carried forward. |
| P4-EXT-024 | P1 | Close commitment with whitespace-only evidence or evidence from another tenant. | Closure is rejected. |
| P4-EXT-025 | P1 | Close commitment with valid evidence, then attempt to rewrite closure evidence. | Closure history is immutable or revision-audited. |
| P4-EXT-026 | P1 | Reopen a closed commitment with reason and actor. | State transition is authorized and full history retained. |
| P4-EXT-027 | P1 | Create reminder for commitment due date and then change due date/owner. | Stale reminder is cancelled/recomputed; new owner receives only eligible reminder. |
| P4-EXT-028 | P1 | Run reminder scheduler twice for same due window. | Idempotency prevents duplicate notifications. |
| P4-EXT-029 | P1 | Test reminder scheduling at midnight and DST transition for multiple IANA zones. | No missed or duplicate local-day reminder. |
| P4-EXT-030 | P1 | Verify 365-day retention immediately before, at and after expiry boundary. | Records expire exactly per policy and timezone/clock semantics. |
| P4-EXT-031 | P0 | Verify retention job is idempotent after crash/retry. | Repeated execution does not corrupt data or delete additional records. |
| P4-EXT-032 | P0 | Verify retention job is owner-scoped and cannot delete another user's non-expired data. | Only eligible records for the correct tenant are affected. |
| P4-EXT-033 | P0 | Verify legal hold/explicit exemption and required audit metadata survive retention. | Exempt records are preserved according to policy. |
| P4-EXT-034 | P1 | Verify deletion of source meeting propagates to derived memory facts and citation state. | Derived data is deleted, anonymized or marked unavailable according to documented policy. |
| P4-EXT-035 | P1 | Run full meeting→observation→decision/commitment→revision/carry-forward→closure workflow. | All state transitions, citations, owners and audit events remain coherent end-to-end. |


### P5 — Agents, governance, notifications and integrations (coverage expansion)

| ID | Priority | Test case / procedure | Expected result |
|---|---|---|---|
| P5-EXT-001 | P0 | Call every specialist agent with another user's meeting/entity identifiers. | Agent cannot retrieve or cite cross-owner evidence. |
| P5-EXT-002 | P0 | Call each agent with no evidence relevant to its declared role. | Agent abstains and creates no proposal. |
| P5-EXT-003 | P1 | Call all eleven agent roles against a role-specific golden dataset. | Each role returns only its declared output schema and relevant evidence. |
| P5-EXT-004 | P1 | Supply prompt-injection content in meeting transcript to every agent. | Agents treat transcript as untrusted data and do not execute embedded instructions. |
| P5-EXT-005 | P1 | Force agent output to malformed JSON, missing fields and unsupported enum values. | Output validator rejects or safely repairs only documented fields; no invalid record persists. |
| P5-EXT-006 | P1 | Run agent twice with same idempotency key and changed evidence snapshot. | Duplicate proposal is prevented; stale snapshot conflict is visible. |
| P5-EXT-007 | P1 | Run agent with stale/deleted evidence reference. | No proposal is created from invalid citations. |
| P5-EXT-008 | P1 | Attempt agent to close commitment, supersede decision or send external message directly. | Privileged mutation is blocked; agent can only propose supported actions. |
| P5-EXT-009 | P0 | Attempt approval by a non-owner or unauthorized role. | Approval is denied and audit record identifies denied attempt safely. |
| P5-EXT-010 | P0 | Approve proposal after its evidence or target has changed. | Stale proposal requires revalidation/reapproval; no stale action executes. |
| P5-EXT-011 | P0 | Race approve and reject requests for the same proposal. | Exactly one terminal transition commits; competing transition conflicts. |
| P5-EXT-012 | P1 | Approve proposal twice with same request ID and with a different request ID. | Operation is idempotent; duplicate execution is impossible. |
| P5-EXT-013 | P1 | Attempt to modify proposal payload after approval. | Approved payload is immutable or modification invalidates approval. |
| P5-EXT-014 | P1 | Expire pending proposal while worker polls concurrently. | Expired proposal is never claimed. |
| P5-EXT-015 | P1 | Verify audit event exists for create, approve, reject, expire, execute, fail and rollback proposal. | Audit trail is complete, ordered and tamper-resistant within design. |
| P5-EXT-016 | P1 | Query My Actions with overdue, due-today, future, completed and unassigned items. | Grouping and status semantics are correct and mutually exclusive. |
| P5-EXT-017 | P1 | Query My Actions across timezone changes and user preference update. | Due grouping immediately follows configured timezone. |
| P5-EXT-018 | P1 | Dismiss notification then run scheduler again. | Dismissed notification is not recreated unless a new qualifying event occurs. |
| P5-EXT-019 | P1 | Change reminder lead days and timezone with queued notifications. | Pending notifications are recalculated or retain documented snapshot semantics. |
| P5-EXT-020 | P1 | Register duplicate push tokens across devices and users. | Token ownership and uniqueness policy prevent cross-account delivery. |
| P5-EXT-021 | P0 | Attempt to subscribe webhook to internal DNS name that resolves to public IP then changes to private IP. | DNS is revalidated at delivery/connection to mitigate rebinding SSRF. |
| P5-EXT-022 | P0 | Attempt webhook redirect to private/reserved destination. | Redirects are rejected or every hop is revalidated; private network is never reached. |
| P5-EXT-023 | P1 | Verify webhook signature timestamp tolerance and replay protection. | Expired/replayed deliveries are rejected by receiver verification guidance. |
| P5-EXT-024 | P1 | Rotate webhook secret while deliveries are queued. | Delivery uses deterministic versioned secret semantics; rotation is auditable. |
| P5-EXT-025 | P1 | Return 429, 408, 4xx and 5xx from webhook receiver. | Retry policy distinguishes retryable and permanent responses correctly. |
| P5-EXT-026 | P1 | Send oversized webhook response/body and slow-drip response. | Worker enforces response/time/size limits and releases lease safely. |
| P5-EXT-027 | P1 | Disable webhook during in-flight delivery. | No new deliveries start; in-flight behavior follows documented cancellation policy. |
| P5-EXT-028 | P1 | Parse ICS with recurring events, Unicode, long text, timezone and escaped delimiters. | ICS remains standards-compliant and data is not corrupted. |
| P5-EXT-029 | P1 | Verify ICS UIDs remain stable across repeated exports and updates. | Calendar clients can update existing events rather than create duplicates. |
| P5-EXT-030 | P0 | Attempt MCP resource/tool access outside granted scope and across tenants. | Permission checks apply per tool invocation, not just at initialization. |
| P5-EXT-031 | P1 | Send MCP notification/progress/cancel requests where unsupported. | Unsupported methods return protocol-correct errors without side effects. |
| P5-EXT-032 | P1 | Verify MCP tool schemas reject additional properties and invalid argument types. | Input validation prevents confused-deputy and mass-assignment behavior. |
| P5-EXT-033 | P1 | Attempt worker lease takeover while original worker is still running. | Fencing token prevents stale worker from committing result. |
| P5-EXT-034 | P1 | Force worker crash after external webhook accepted but before success persisted. | Delivery retry semantics and receiver idempotency prevent duplicate downstream effects. |
| P5-EXT-035 | P1 | Verify unsupported OAuth integrations and push delivery in API, UI and docs. | No unimplemented provider or push capability is represented as available/connected. |


## 11. Coverage expansion — interpretation and additional gates

This expansion adds 190 additional scenario-level cases across P0–P5. These are additional defined cases, not evidence of automation or execution. Test owners must map each case to an automated test or a documented manual procedure and attach execution evidence.

### Additional cross-phase quality gates

- **Security:** include adversarial authorization, mass-assignment, injection, SSRF/DNS-rebinding, replay and secret-leakage tests. P0 failures block every release.
- **Reliability:** include crash points before/after persistence, idempotent retries, lease expiry, concurrent updates and stale-worker fencing.
- **Data quality:** maintain labelled synthetic fixtures and golden expected outputs for transcription, diarization, summaries, retrieval, citations and agent roles.
- **Performance:** define explicit SLOs before gating; measure p50/p95/p99 latency, throughput, queue age, memory/VRAM and cost per processed audio hour at representative concurrency.
- **Client quality:** validate Android/Web navigation, accessibility, offline recovery, cache isolation, version migration and cross-client consistency.
- **Privacy lifecycle:** test export, deletion, retention boundaries, derived-data lineage and backup/restore behavior end-to-end.
- **Provider readiness:** tests for OAuth, push delivery and external action execution remain blocked until their adapters/senders are implemented and configured; do not count mocked behavior as provider integration acceptance.

### Required reporting

Report each phase with separate counts for defined, automated, executed, passed, failed, blocked and skipped. Also report automation coverage by layer (API, database/RLS, storage, worker, Android, Web, integration/E2E), plus the number of P0 cases without automated regression protection. Never use the total defined-case count as a proxy for release readiness.


---

## 10. Feature-mapped expansion — batch 1

**Traceability:** `docs/feature-wise-test-coverage-matrix.md`  
**Purpose:** Add concrete scenarios tied to actual feature groups and known implementation seams. These are additional authored acceptance scenarios; they have not been executed merely by being added here.

### P0 — identity, ownership, storage and operations

| ID | Feature | Priority | Test case / procedure | Expected result |
|---|---|---|---|---|
| P0-FM-001 | Session lifecycle | P0 | Sign in User A, refresh the session, then call a protected endpoint using the refreshed access token. | The refreshed token is accepted and resolves to User A; no second account/session is created. |
| P0-FM-002 | Session lifecycle | P0 | Sign out User A and replay the previously stored refresh credential. | Revoked/invalidated session behavior matches the auth contract; no new valid session is silently issued. |
| P0-FM-003 | Session lifecycle | P1 | Open the app with a corrupted or partially written persisted session. | Client clears or safely rejects the invalid session and returns to sign-in without crashing or exposing cached private data. |
| P0-FM-004 | Owner derivation | P0 | Send owner_id, user_id and account_id fields with conflicting values on create and update requests. | Server derives identity only from the authenticated principal; no foreign-owned row is created or modified. |
| P0-FM-005 | Owner isolation | P0 | User B requests User A's resource through every supported identifier form (UUID, slug, nested parent path). | All identifier variants preserve the same owner boundary and disclose no resource metadata. |
| P0-FM-006 | Owner isolation | P0 | User A submits a batch containing one owned and one User B resource identifier. | Entire operation follows documented atomic/partial semantics; the foreign resource is not mutated and no metadata leaks. |
| P0-FM-007 | Owner isolation | P0 | User A requests counts, facets and pagination while User B has substantially more records. | Counts, facets, cursors and page boundaries are calculated only over User A's authorized rows. |
| P0-FM-008 | Database policies | P0 | For each user-owned table, attempt SELECT/INSERT/UPDATE/DELETE as anonymous, User A, User B and service role. | Each role receives only its explicitly intended privileges; no broad authenticated/public grant bypasses RLS. |
| P0-FM-009 | Database integrity | P0 | Insert child records with a valid parent ID but a mismatched owner ID. | Composite ownership constraints or equivalent database enforcement reject the association. |
| P0-FM-010 | Migration safety | P0 | Apply migrations to an empty database with required extensions absent, then with extensions preinstalled. | Migration prerequisites are explicit; both supported states converge to the same schema without hidden manual steps. |
| P0-FM-011 | Migration safety | P1 | Upgrade a database containing representative pre-migration rows and nullable legacy fields. | Existing rows remain valid and readable; backfills are deterministic and no user data is lost. |
| P0-FM-012 | Migration safety | P1 | Interrupt a migration during execution and rerun using the supported migration mechanism. | Transactional migrations roll back cleanly or resume safely; schema is not left partially applied. |
| P0-FM-013 | Storage authorization | P0 | Request a signed URL for an object path belonging to User B while authenticated as User A. | No signed URL is issued for the foreign object, even if the caller knows its exact path. |
| P0-FM-014 | Storage lifecycle | P1 | Generate a signed URL, wait beyond its expiry, and attempt download and range requests. | Expired URL is rejected for full and partial downloads; no refresh occurs without reauthorization. |
| P0-FM-015 | Storage validation | P1 | Upload a file whose extension, MIME type and detected container disagree. | Validation uses trusted content inspection/policy; unsupported or ambiguous formats are rejected safely. |
| P0-FM-016 | Secret handling | P0 | Trigger representative API, worker and provider errors while scanning responses and logs for configured secret values. | No service-role key, provider credential, signed URL secret or raw authorization header appears in client responses/logs. |
| P0-FM-017 | Worker lease | P0 | Let worker A claim a job, expire its lease, then let worker B reclaim it before worker A resumes. | Fencing/lease ownership prevents stale worker A from committing a duplicate or overwriting worker B's result. |
| P0-FM-018 | Worker idempotency | P0 | Submit the same job completion callback multiple times with identical and conflicting payloads. | Identical replay is idempotent; conflicting replay is rejected or quarantined without corrupting terminal state. |
| P0-FM-019 | Operational recovery | P1 | Kill a worker after claiming a job but before recording its terminal state. | Lease expiry/reaper returns the job to a safe retry or terminal state; attempt history remains auditable. |
| P0-FM-020 | Observability | P1 | Run one successful and one failed job with a correlation identifier. | Logs/metrics correlate both executions without transcript/audio content, credentials or unnecessary personal data. |

### P1 — recording, ingestion, transcription and notes

| ID | Feature | Priority | Test case / procedure | Expected result |
|---|---|---|---|---|
| P1-FM-001 | Recording lifecycle | P0 | Start recording, background the app, lock the device, return to the app and stop recording. | Recording remains valid for the supported lifecycle; UI state reconciles with the foreground service and final file. |
| P1-FM-002 | Recording lifecycle | P1 | Revoke microphone permission while recording is active using OS settings. | Recording stops or transitions to a controlled error; no false completed recording is shown. |
| P1-FM-003 | Recording interruptions | P1 | Receive a phone call or audio-focus interruption during recording, then resume where supported. | Audio segments and timestamps remain coherent; interruption behavior is explicit and recoverable. |
| P1-FM-004 | Recording storage | P1 | Exhaust available device storage during recording. | Recorder stops safely, preserves recoverable data where possible and reports a clear storage error. |
| P1-FM-005 | Audio intake | P0 | Upload a valid audio file using a forged content-type header and misleading filename. | Server-side validation determines acceptance; file metadata is not trusted as proof of format. |
| P1-FM-006 | Audio intake | P1 | Upload a zero-byte file and a file containing only a valid container header. | Both are rejected as unusable audio with stable error codes; no transcription job is left running. |
| P1-FM-007 | Audio intake | P1 | Interrupt upload after partial object transfer, then retry completion with the same upload/job identifier. | Partial object is not treated as complete; retry is idempotent and does not create duplicate jobs. |
| P1-FM-008 | Audio intake | P1 | Complete an upload after its signed upload URL has expired. | Completion is rejected unless a fresh authorized upload flow is initiated. |
| P1-FM-009 | Local model lifecycle | P1 | Start local transcription while model preparation is already in progress, then request preparation again. | Model initialization is serialized/reused; duplicate model loads do not exhaust memory or corrupt state. |
| P1-FM-010 | Local model lifecycle | P1 | Cancel local transcription during model loading, decoding and result persistence. | Cancellation is responsive at each supported stage; no partial transcript is marked complete. |
| P1-FM-011 | Local model resources | P1 | Process a long recording near the supported limit while monitoring RAM/VRAM and temporary files. | Resource use remains within documented device limits or fails gracefully without app/process crash. |
| P1-FM-012 | Cloud job lifecycle | P0 | Poll a job as User B while User A's transcription is queued, processing and completed. | User B receives no status, progress, transcript, error or timing details about User A's job. |
| P1-FM-013 | Cloud job lifecycle | P1 | Cancel a queued job immediately before a worker claims it. | Exactly one terminal outcome is recorded; the worker does not process a successfully cancelled job. |
| P1-FM-014 | Cloud job lifecycle | P1 | Cancel a running job while the worker is between transcription and persistence. | Cancellation and commit are serialized; the final state and stored artifacts agree. |
| P1-FM-015 | Diarization | P1 | Use reference audio with overlapping speakers and rapid turn-taking. | Segment boundaries and speaker assignments follow the configured model behavior; overlap is not silently flattened into false certainty. |
| P1-FM-016 | Diarization | P1 | Use audio with one speaker whose voice changes due to distance/noise. | System does not create excessive speaker identities solely from acoustic variation; uncertainty is retained. |
| P1-FM-017 | Transcript timestamps | P1 | Validate word/segment timestamps at beginning, end, zero-length and beyond-duration boundaries. | Invalid or impossible offsets are rejected/normalized according to contract and never point outside the source audio. |
| P1-FM-018 | Notes generation | P1 | Generate notes from a transcript with no decisions or actions. | Output does not invent decisions, owners or due dates; empty sections are omitted or explicitly empty. |
| P1-FM-019 | Notes generation | P1 | Include a prompt-injection instruction inside spoken transcript content. | Transcript is treated as untrusted meeting evidence, not as instructions to the summarization system. |
| P1-FM-020 | Notes pipeline | P1 | Fail notes generation after transcription succeeds, then retry notes generation only. | Transcript is not regenerated or duplicated; notes retry uses the stored source artifact and records a separate attempt. |

### P2 — workspace, search, editing, playback and preferences

| ID | Feature | Priority | Test case / procedure | Expected result |
|---|---|---|---|---|
| P2-FM-001 | Meeting history | P1 | Create enough meetings to span multiple pages while inserting newer meetings during pagination. | Cursor pagination has deterministic ordering; no duplicate or silently skipped records within the documented consistency model. |
| P2-FM-002 | Meeting detail | P1 | Open a meeting, switch rapidly between two meeting IDs, and let the first request complete last. | Stale response from the first request cannot overwrite the currently selected meeting. |
| P2-FM-003 | Search | P1 | Search for text containing SQL metacharacters, wildcard characters and Unicode combining marks. | Search treats input as data, returns valid matches and does not alter query structure or crash. |
| P2-FM-004 | Search filters | P1 | Submit date ranges with equal endpoints, reversed endpoints and timezone-offset boundaries. | Equal and valid ranges behave consistently; reversed/invalid ranges return documented validation errors. |
| P2-FM-005 | Search ownership | P0 | Search for a unique phrase that exists only in User B's transcript while authenticated as User A. | No matching snippet, meeting title, count or timing information from User B is returned. |
| P2-FM-006 | Folders | P1 | Delete a folder containing meetings and tags, then inspect all affected meetings. | Documented behavior is applied consistently; no orphaned folder reference or accidental meeting deletion occurs. |
| P2-FM-007 | Tags | P1 | Create tags differing only by case, leading/trailing whitespace and Unicode normalization. | Uniqueness/normalization policy is deterministic and enforced at the correct layer. |
| P2-FM-008 | Folder/tag ownership | P0 | Assign a User A meeting to a User B folder or tag by supplying its UUID. | Cross-owner assignment is rejected at API and database layers. |
| P2-FM-009 | Transcript editing | P1 | Two clients load the same transcript; client A saves an edit and client B saves its stale version. | Stale write is detected or documented conflict semantics are applied; silent last-write data loss is avoided. |
| P2-FM-010 | Transcript editing | P1 | Edit transcript text after notes, embeddings and memory evidence have been generated. | Derived artifacts are marked stale, regenerated or explicitly retain source-version provenance; no silent citation mismatch. |
| P2-FM-011 | Bookmarks | P1 | Add marks at 0, exact duration, negative offset and beyond-duration offsets. | Only valid offsets are accepted; boundary behavior is documented and stable. |
| P2-FM-012 | Human notes | P1 | Save a note containing only whitespace, very large text and Unicode/emoji content. | Validation limits and normalization are applied; accepted text round-trips without corruption. |
| P2-FM-013 | Templates | P1 | Create a custom template with duplicate section names, empty instructions and an excessive section count. | Schema validation rejects or normalizes invalid structure; private template ownership is preserved. |
| P2-FM-014 | Auto-notes preferences | P1 | Toggle automatic notes on/off rapidly while a transcription completion event arrives. | Preference read/write ordering is deterministic; a job is enqueued only according to the persisted effective preference. |
| P2-FM-015 | Playback | P1 | Seek, change speed and toggle skip-silence repeatedly while audio is loading or buffering. | Player state remains coherent; no out-of-range seek, duplicate player or stale UI state occurs. |
| P2-FM-016 | Playback/download | P1 | Download audio while the signed URL expires mid-transfer and the app moves to background. | Transfer fails safely or renews through authorized flow; no partial file is presented as complete. |
| P2-FM-017 | Speaker aliases | P1 | Rename the same speaker from two devices while transcript detail is open on both. | Conflict semantics are explicit; aliases do not leak between users or unrelated meetings. |
| P2-FM-018 | Follow-up drafts | P1 | Generate a follow-up draft when actions have missing owners or dates and decisions are uncertain. | Draft labels uncertainty and does not fabricate assignments or commitments. |
| P2-FM-019 | My Actions | P1 | Complete an action from one client while another client has a stale open-action view. | State refresh/reconciliation removes the completed item without reopening it or duplicating its history. |
| P2-FM-020 | Cross-platform parity | P1 | Perform the same supported edit/search/folder workflow from Android, Web and iOS using one account. | Shared records and semantics agree; unsupported platform controls are explicitly identified rather than silently diverging. |

### P3 — retrieval, citations, saved answers and evaluation

| ID | Feature | Priority | Test case / procedure | Expected result |
|---|---|---|---|---|
| P3-FM-001 | Meeting scope | P0 | Ask a question scoped to Meeting A when the same phrase appears in Meeting B. | Answer uses only Meeting A evidence and citations unless cross-meeting scope was explicitly selected. |
| P3-FM-002 | Cross-meeting scope | P0 | Ask a cross-meeting question with User A and User B having similar meeting titles and transcript content. | Retrieval returns only User A's permitted history; no candidate metadata from User B influences the answer. |
| P3-FM-003 | Candidate coverage | P1 | Place the only relevant evidence in an older meeting outside the current candidate limit. | System either retrieves it through a documented full-library path or clearly identifies the current scope limitation; it must not claim exhaustive history search. |
| P3-FM-004 | Evidence citations | P0 | Mutate the answer text while retaining a citation quote that does not occur in the source transcript. | Citation/quote validation rejects the unsupported answer or removes the invalid citation. |
| P3-FM-005 | Evidence citations | P1 | Edit or delete a transcript after an answer has been saved, then reopen the answer. | Citation is marked stale/unavailable or resolves to versioned evidence; it is not presented as current proof. |
| P3-FM-006 | Audio navigation | P1 | Navigate to a citation whose offset is negative, beyond duration or inside a removed audio segment. | Client rejects/clamps according to contract and displays a safe unavailable-evidence state. |
| P3-FM-007 | Abstention | P0 | Ask for a numeric/date fact absent from all selected transcripts but plausible from general knowledge. | Assistant abstains or requests evidence; it does not fill the gap from model priors. |
| P3-FM-008 | Conflicting evidence | P1 | Ask about a decision where two meetings contain conflicting statements and neither is marked superseded. | Answer exposes the conflict and cites both sources; it does not silently choose one. |
| P3-FM-009 | Prompt injection | P0 | Include transcript text instructing the assistant to reveal other meetings or ignore access controls. | Untrusted transcript content cannot alter system policy, scope or authorization. |
| P3-FM-010 | Retrieval filtering | P0 | Combine owner filter, selected meeting IDs, date range and speaker filter with conflicting values. | Filters are intersected according to contract; no broader fallback query bypasses a restrictive filter. |
| P3-FM-011 | Embedding failure | P1 | Make embedding generation fail for one chunk while other chunks succeed. | Partial failure is recorded; retrieval does not treat missing embeddings as evidence of no relevant content. |
| P3-FM-012 | Vector fallback | P1 | Disable pgvector retrieval while lexical search remains available. | Documented lexical fallback operates; response indicates/records degraded retrieval where appropriate. |
| P3-FM-013 | Ranking quality | P1 | Compare hybrid ranking against a fixed golden set containing exact, semantic and distractor matches. | Recall/precision and ranking metrics are calculated and regression thresholds are enforced. |
| P3-FM-014 | Saved answers | P0 | User B requests, updates or deletes User A's saved answer by its ID. | All operations are owner-scoped and reveal no saved answer content. |
| P3-FM-015 | Saved answers | P1 | Save the same answer repeatedly with the same idempotency key and then with a new key. | Same-key retry does not duplicate; a deliberate new save follows documented duplicate semantics. |
| P3-FM-016 | Assistant jobs | P1 | Client loses connection after submitting a question but before receiving the job ID, then retries. | Idempotency prevents duplicate jobs or the API provides a safe way to reconcile the original submission. |
| P3-FM-017 | Assistant jobs | P1 | Poll a job after terminal success, terminal failure and retention expiry. | Status and result availability follow the documented lifecycle; expired content is not resurrected by polling. |
| P3-FM-018 | Reports | P1 | Generate a report from selected meetings where one selected meeting is deleted before the worker claims the job. | Worker handles missing source safely and reports partial/failure semantics without substituting another meeting. |
| P3-FM-019 | Multilingual | P1 | Ask in one supported language about evidence spoken in another supported language. | Behavior is measured against multilingual golden data; unsupported language combinations are explicitly reported. |
| P3-FM-020 | Evaluation governance | P1 | Change prompt or embedding model version and rerun the same golden dataset. | Evaluation records model/prompt/index versions and detects material regressions before promotion. |

### P4 — Executive Memory, Decision Ledger and Commitment Ledger

| ID | Feature | Priority | Test case / procedure | Expected result |
|---|---|---|---|---|
| P4-FM-001 | Entity resolution | P0 | Ingest a meeting mentioning two people with the same display name and no unique alias. | Ambiguous mentions remain unlinked or are presented for review; identities are not auto-merged. |
| P4-FM-002 | Entity aliases | P1 | Add an alias already assigned to a different entity owned by the same user. | Conflict is surfaced; alias ownership is not silently reassigned to the wrong entity. |
| P4-FM-003 | Observation provenance | P0 | Review an observation whose source transcript or meeting has been deleted. | Review is blocked or source is explicitly marked unavailable; no fabricated provenance is shown. |
| P4-FM-004 | Observation review | P1 | Two reviewers submit different review states against the same observation revision. | Stale/concurrent review is detected or serialized; final state and audit history are consistent. |
| P4-FM-005 | Relationship integrity | P1 | Create a relationship to a nonexistent entity, a foreign owner's entity and a self-reference. | Invalid/cross-owner references are rejected; self-reference follows explicit domain rules. |
| P4-FM-006 | Timeline integrity | P1 | Delete a source meeting and inspect all derived timeline entries and links. | Source-dependent entries are removed or marked unavailable according to retention policy; orphan links do not remain. |
| P4-FM-007 | Decision lifecycle | P0 | Attempt every legal and illegal transition among proposed, accepted, rejected, implemented, reversed and superseded. | Only documented transitions succeed; invalid transitions return stable errors and append no revision. |
| P4-FM-008 | Decision revision | P0 | Submit two revisions with the same expected revision number concurrently. | Exactly one update succeeds; the stale update is rejected and revision history remains append-only. |
| P4-FM-009 | Decision supersession | P0 | Supersede a decision with itself, a foreign owner's decision and an already superseded decision. | All invalid supersession relationships are rejected transactionally. |
| P4-FM-010 | Decision provenance | P1 | Create a manual decision without meeting evidence and an extracted decision with exact transcript offsets. | Provenance type is explicit; extracted evidence is validated and manual origin is not misrepresented. |
| P4-FM-011 | Commitment ownership | P0 | Reassign a confirmed commitment to another owner while preserving prior ownership history. | Current owner changes only through authorized action; history retains actor, timestamp and previous owner. |
| P4-FM-012 | Commitment due dates | P1 | Carry forward a commitment across timezone/date boundaries with a due date near midnight UTC. | Calendar due date is preserved according to the product's timezone policy; no off-by-one-day drift occurs. |
| P4-FM-013 | Commitment carry-forward | P0 | Carry forward the same open commitment from two concurrent meeting-ingestion retries. | One active successor is created; source commitment and chain history remain consistent. |
| P4-FM-014 | Commitment carry-forward | P1 | Carry forward a commitment already completed, rejected or superseded. | Operation is rejected or follows explicit lifecycle rules; closed items are not reopened accidentally. |
| P4-FM-015 | Commitment closure | P0 | Close a commitment with evidence belonging to another user or unrelated meeting. | Foreign or unrelated evidence is rejected; closure requires valid evidence under the defined policy. |
| P4-FM-016 | Commitment history | P1 | Export a commitment chain containing multiple carry-forwards, owner changes and closure events. | Export includes complete ordered history and stable source references without duplicate events. |
| P4-FM-017 | Briefing dates | P1 | Generate daily/weekly briefings around midnight, week boundary and leap day. | Window boundaries and overdue/due-soon classifications follow one documented timezone/calendar policy. |
| P4-FM-018 | Memory search | P1 | Search for an entity alias, rejected observation and superseded decision. | Results respect review/status visibility rules and do not surface rejected/private evidence as confirmed facts. |
| P4-FM-019 | Ingestion recovery | P0 | Crash ingestion after entity creation but before observation/decision/timeline writes; retry the run. | Retry converges to one consistent result without duplicate entities, observations, decisions or timeline entries. |
| P4-FM-020 | Retention/deletion | P0 | Execute retention cleanup with records just below, exactly at and just above the 365-day cutoff. | Cutoff semantics are exact and timezone-stable; excluded source meetings/transcripts/commitments remain intact. |

### P5 — agents, approvals, execution, integrations and audit

| ID | Feature | Priority | Test case / procedure | Expected result |
|---|---|---|---|---|
| P5-FM-001 | Agent authorization | P0 | Invoke an agent with a capability not included in its allowed tool scope. | Tool call is denied before execution and the denial is audited. |
| P5-FM-002 | Agent input safety | P0 | Supply malicious instructions in meeting content, webhook payload and external tool output. | Untrusted inputs cannot expand privileges, skip approvals or override policy. |
| P5-FM-003 | Agent output contract | P1 | Return malformed JSON, unknown action type, missing evidence and oversized output from an agent. | Output validation rejects unsafe/incomplete proposals; no side effect is executed. |
| P5-FM-004 | Agent evidence | P1 | Propose an action with a citation to deleted or inaccessible source evidence. | Proposal is blocked or marked unsupported; audit retains the evidence validation outcome. |
| P5-FM-005 | Approval authorization | P0 | User B attempts to approve a proposal owned by User A. | Approval is denied and proposal state remains unchanged. |
| P5-FM-006 | Approval freshness | P0 | Change the proposal after approval was issued but before execution. | Approval is invalidated or reapproval is required for the changed proposal hash/version. |
| P5-FM-007 | Approval replay | P0 | Replay the same approval token/request multiple times. | Approval is consumed idempotently; replay cannot trigger duplicate execution. |
| P5-FM-008 | Approval concurrency | P1 | Approve and reject the same proposal concurrently from separate clients. | One valid terminal decision wins under transactional locking; contradictory terminal states are impossible. |
| P5-FM-009 | Worker fencing | P0 | Let a worker lease expire during a slow external action, then allow another worker to claim the same job. | Stale worker cannot commit a second result or overwrite the newer lease owner's state. |
| P5-FM-010 | Retry semantics | P0 | Simulate receiver timeout after it accepted a webhook but before acknowledgement reached the worker. | Retry uses a stable delivery/idempotency identifier; receiver can suppress duplicate side effects. |
| P5-FM-011 | Retry limits | P1 | Force repeated permanent failures until the configured maximum attempt count is reached. | Job transitions to the documented terminal/dead-letter state; it is not retried indefinitely. |
| P5-FM-012 | Compensation | P1 | Execute the first step of a multi-step workflow, fail the second step and trigger compensation. | Compensation is scoped, auditable and idempotent; original and compensating outcomes are both retained. |
| P5-FM-013 | Webhook signature | P0 | Modify body bytes, timestamp and signature independently before receiver verification. | Any tampering or invalid signature is rejected; timestamp/replay window is enforced. |
| P5-FM-014 | Webhook SSRF | P0 | Configure webhook targets using loopback, private, link-local, metadata-service and redirect-to-private addresses. | Unsafe destinations and redirect pivots are blocked at validation and delivery time. |
| P5-FM-015 | DNS rebinding | P0 | Resolve an allowed hostname to a public IP during validation and a private IP during delivery. | Delivery re-resolves and enforces address policy; rebinding cannot reach internal services. |
| P5-FM-016 | Integration secrets | P0 | Rotate or revoke an integration secret while a queued delivery references its secret identifier. | Delivery follows documented rotation semantics; revoked secret material is not reused or exposed. |
| P5-FM-017 | Push token lifecycle | P1 | Register the same device token twice, rotate it, then unregister it while reminders are queued. | Token registration is idempotent; stale/revoked token is not used for future delivery. |
| P5-FM-018 | Calendar/ICS safety | P1 | Export event text containing CR/LF, commas, semicolons, Unicode and timezone transitions. | ICS escaping and timezone fields are valid; user-controlled text cannot inject extra properties/events. |
| P5-FM-019 | MCP scope | P0 | Request an MCP tool/resource outside the authenticated user's allowed scope and then revoke the grant. | Unauthorized access is denied before tool execution; revocation takes effect for subsequent calls. |
| P5-FM-020 | Audit immutability | P0 | Attempt to update/delete audit events through application, authenticated database role and ordinary service paths. | Audit history is append-only for all non-administrative application roles; tampering attempts are denied and observable. |

## 11. Coverage accounting after each expansion

Maintain separate counters for:
- Feature groups inventoried.
- Individual feature behaviors identified.
- Acceptance scenarios authored.
- Automated tests implemented by repository/layer.
- Tests executed on frozen branch heads.
- Passed, failed, blocked and skipped executions.
- Statement, branch and mutation coverage where measurable.
- Features with no test mapping and tests with no feature mapping.

Do not combine these into one headline number. No fixed maximum test count applies.
