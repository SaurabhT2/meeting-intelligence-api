# Phase 3 — Conversational and Cross-Meeting Intelligence (V2)

Source of truth: `Meeting_Intelligence_Combined_Plan_v3.md`.

Target: 5–7 weeks; 75% cumulative planned Otter.ai feature-scope parity.

## Scope and sequencing

1. Per-meeting Q&A first.
2. Cross-meeting Q&A after retrieval permissions and evaluation are in place.
3. Evidence-linked answers with transcript citations and timestamp navigation.
4. Abstention when evidence is insufficient.
5. Saved answers/notes, reports from selected meetings, semantic search, hybrid lexical + vector retrieval, and multilingual retrieval.
6. Unanswered-question and cross-meeting contradiction detection.
7. Mandatory owner/tenant-scoped retrieval, evaluation harness, prompt versioning/output validation.
8. Interactive scheduler priority and optional opt-in cloud model only under the Phase 0 privacy/model-routing decision.

Real-time Q&A and asking while recording (P3-11/P3-12) remain Future and are not Phase 3 exit requirements.

## Release exit criteria

- Natural-language questions work over one meeting and permitted history.
- Answers cite the exact meeting and transcript/audio evidence.
- Retrieval respects owner, tenant and sharing boundaries; automated cross-user tests pass.
- Unsupported questions produce a clear abstention, not an invented answer.
- Evaluation measures correctness, citation precision, retrieval recall and latency.
- Saved answers/reports are private and deletable with their owning data.
- No production database migration, Edge Function, policy change or deployment is implied by branch commits.

## API implementation status

| Feature | Status |
|---|---|
| P3-01 per-meeting Q&A | Implemented through durable local-worker queue; client E2E pending |
| P3-02 cross-meeting Q&A | Hybrid lexical/vector retrieval across up to 20 candidate meetings (top 10 lexical + 10 recent); full-library candidate coverage pending |
| P3-03 evidence citations | Implemented with exact-quote validation |
| P3-04 audio timestamp navigation | Web/Android/iOS citation navigation integrated; physical-device E2E pending |
| P3-05 abstention | Implemented when citations are absent/invalid and when lexical retrieval finds no evidence (semantic-only matches remain eligible) |
| P3-06 saved answers | Owner-scoped save/list/delete API; Web, Android and iOS browse/delete UI implemented; RLS migration applied to test project only |
| P3-07 selected-meeting reports | Web report builder queues selected-meeting reports through the durable assistant job API and persists them as owner-scoped saved answers; Android/iOS report UI pending; synchronous `/reports` endpoint remains a local-development scaffold |
| P3-08 semantic search | Local Ollama embeddings (`nomic-embed-text`) + pgvector index and owner-filtered RPC implemented; local worker E2E pending |
| P3-09 hybrid lexical/vector retrieval | Implemented with reciprocal-rank fusion and lexical fallback; DB smoke test and unit coverage added |
| P3-10 multilingual semantic retrieval | Pending |
| P3-13 unanswered questions | Initial selected-meeting analysis endpoint plus Web report output display implemented; quality evaluation pending |
| P3-14 contradiction detection | Initial selected-meeting analysis endpoint plus Web report output display implemented; quality evaluation pending |
| P3-15 owner/tenant retrieval isolation | Explicit owner filters, service-role-only vector/queue tables, RLS enabled; automated adversarial cross-user tests pending |
| P3-16 evaluation harness | Unit tests for chunking, embeddings, hybrid ranking, citations and abstention; golden-set harness pending |
| P3-17 prompt versioning/output validation | Initial versioned prompt and exact-quote/citation validation implemented |
| P3-18 interactive scheduler priority | Pending; depends on P0-18 |
| P3-19 opt-in cloud model | Disabled; Phase 0 decision required |

The synchronous Q&A endpoints remain available for local development. The durable assistant job queue, owner-scoped status endpoint, SQL lease/retry functions, and local-worker processor are committed. Web, Android, and iOS clients now submit and poll `/assistant/jobs`; local-worker and physical-device E2E checks remain release gates. CI must be verified against the final branch head; the latest API Vercel status check is currently blocked by the account build-rate limit. The worker shares the existing local Ollama endpoint and round-robins assistant jobs with transcription and meeting-notes jobs. The `20261129070259_p3_assistant_jobs.sql`, `20261129071011_p3_semantic_retrieval.sql`, `20261129071353_p3_semantic_retention.sql`, `20261129071440_p3_vector_fk_index.sql`, `20261129071707_p3_retention_trigger_permissions.sql`, `20261129071826_p3_retention_trigger_grants.sql`, `20261129072029_p3_assistant_owner_scope.sql`, and `20261129072823_p3_vector_text_minimization.sql` migrations are applied to the dedicated Whisper test project only. The queue and vector tables have RLS enabled, no authenticated table grants, and service-role access. Transactional queue and vector-search smoke tests passed and were rolled back; the chunk table is empty after validation. The vector extension is installed at version 0.8.2. The vector table stores embeddings, content hashes and timestamps only—no duplicate transcript text; the local worker maps vector hits to transcript chunks held in memory. The security advisor's RLS-without-policy notice is intentional for these service-role-only tables. The local worker must set `MEETING_ASSISTANT_OWNER_ID`; the claim RPC was smoke-tested to return zero jobs for a different owner and one job for the configured owner. The current local package still uses a trusted service-role credential and is therefore development/test only—never ship that credential to customers. Production needs a hosted worker or per-user worker authentication. A Vercel-hosted API cannot reach an Ollama process bound to the user's PC by default; do not expose the PC's Ollama port publicly.

Cross-meeting candidate selection balances the top 10 lexical matches with the 10 most recent permitted meetings, then performs local embedding retrieval and reciprocal-rank fusion within that bounded set. Full-library background indexing and multilingual retrieval remain open. `nomic-embed-text` is the current 768-dimensional local embedding default. Phase 0 decisions on benchmark languages and optional cloud-model routing remain open; cloud routing stays disabled. Do not call Phase 3 complete until all mandatory exit criteria pass.


## Verification update — 29 November 2026

- Hardened lexical fallback: when no query terms match transcript evidence, the retrieval layer now returns an empty evidence set so the assistant abstains instead of prompting the model with unrelated transcript material. Added regression coverage for both unmatched terms and stopword-only questions.
- Fixed a worker startup edge case: when `MEETING_ASSISTANT_OWNER_ID` is intentionally unset, the transcription and notes workers can still start with the assistant worker disabled.
- The API commits for these fixes were created on `feature/phase3-conversational-intelligence`: `de84565`, `6f92fe1`, `9ec5bab`.
- The Vercel status check on these commits reports a build-rate-limit failure (`upgradeToPro=build-rate-limit`). This is an account/build-capacity blocker, not a Python test result. GitHub Actions runs are now returned, but the latest jobs fail before runner allocation (`runner_id=0`, no steps or logs). The latest successful API workflow run predates vector text minimization, so API tests remain unverified on the final branch head.
- Supabase test project migration history includes all eight Phase 3 migrations through `20261129072029`. Read-only schema inspection confirms RLS is enabled on the assistant answers, jobs and vector-chunk tables. The answers table has authenticated owner-scoped SELECT/INSERT/DELETE policies; the jobs and vector tables intentionally have no authenticated grants or policies and are service-role-only.
- Supabase security advisor reports the expected informational RLS-without-policy notices for the service-role-only jobs/chunks tables, plus an unrelated Auth leaked-password-protection warning. No production schema or deployment changes were made.

Remaining release gates: execute the API test suite and static checks on the final branch head; restore a successful deployment/CI signal; verify the local GPU worker against the real Ollama + Supabase test environment; run adversarial cross-account retrieval tests; complete dedicated report persistence and mobile report UI; and perform browser plus physical-device E2E tests. Phase 3 is not release-complete.


## Integration configuration update — 29 November 2026

- Android debug and iOS default API bases now target the verified Phase 3 API preview alias: `https://whisper-platform-api-git-feature-phase3-co-f77106-saurabhtiwari.vercel.app`. Android release builds now require an explicit `RELEASE_API_BASE_URL` instead of silently falling back to a preview API.
- Phase 3 branch-scoped, non-secret Vercel environment variables are configured for the API and web projects. The web branch now has the API preview URL, Supabase project URL, publishable key and private audio bucket configured. The web `.env.example` matches those test settings.
- The API branch still needs `SUPABASE_SERVICE_ROLE_KEY` added as a sensitive Preview environment variable scoped only to `feature/phase3-conversational-intelligence`. It was not read, copied, or exposed in chat. Until that is added, the API preview cannot access the durable Supabase queue/repositories.
- The existing READY API preview alias currently points to commit `6ccd0e5`; it predates the latest retrieval-abstention and worker-startup fixes. A new deployment is required to include those changes and pick up the new environment variables.
- A new web preview deployment was attempted but Vercel returned HTTP 402 `api-deployments-free-per-day` (retry after 24 hours). The API Vercel check also reports the account build-rate limit. No production deployment was attempted.
- Android CI passed on the saved-answer UI commit (unit tests, lint, debug build, 16 KB alignment and APK artifact upload; run `46237752335`). iOS simulator CI passed on the saved-answer UI commit (run `46237812777`). The Web production build passed before the latest selected-report UI commit; the newest Web and API jobs have not received runners. No production deployment was attempted.
