# P1-28 security acceptance runbook

## Scope
Authentication, user isolation, encryption and Supabase Row-Level Security (RLS) across API, Android, Web, iOS and Supabase.

## Source implementation confirmed
- API bearer authentication verifies Supabase JWT signatures through project JWKS and enforces the configured algorithm allowlist, audience, issuer, expiry and non-empty subject (app/core/auth.py).
- User-owned meeting, transcript, artifact, device-sync, transcription-job, live-session/live-chunk and integration-connection tables have RLS enabled with owner predicates in their migrations.
- Core user-data grants are least-privilege; anonymous access is revoked. Server-owned notes, assistant and local-inference queues are service-role-only.
- Live audio upload has an authenticated INSERT policy constrained to live/<auth.uid()>/...; direct authenticated Storage reads, updates and deletes are intentionally not exposed.
- API audio access uses a private bucket through server-only service-role credentials and owner-authenticated API operations that issue short-lived signed URLs.
- Android session and PKCE state are AES-GCM encrypted using a non-exportable Android Keystore key (KeystoreBox / SecureSessionStore).
- Web uses Supabase SDK session persistence, refresh and URL callback detection (src/lib/supabase.ts).
- iOS stores session data in Keychain with kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly (Services/SessionStore.swift).
- OAuth provider credentials are stored in Supabase Vault; the credential-writing function is service-role-only and does not return token material to clients.

## Automated acceptance and CI
The P1-28 acceptance entry point is:

    psql "$SUPABASE_DB_URL" -X -v ON_ERROR_STOP=1 -v owner_id="$OWNER_UUID" -v other_owner_id="$OTHER_UUID" -f tests/acceptance/p1_28_security.sql

It composes the existing phase1_owner_isolation.sql adversarial test with additional catalog checks for:
- RLS enablement on the user-owned and server-owned security tables.
- Anonymous-role denial across user-owned tables.
- Service-role-only access to notes, assistant, and local-inference queues and their worker functions.
- Private meeting-audio bucket configuration and absence of direct public/authenticated Storage read/mutation policies.
- Positive live-audio upload under the caller's own namespace and rejection of a cross-owner namespace upload.

The API CI workflow invokes this P1-28 entry point after resetting local Supabase and provisioning the private synthetic audio bucket. It uses only two seeded synthetic identities and rolls back all test fixtures. The underlying phase1_owner_isolation.sql also checks cross-owner meeting/transcript/artifact/job access, direct Storage read denial, object-move denial and service-role Storage privileges.

Other existing platform checks remain relevant:
- tests/acceptance/phase0_4_supabase.sql
- tests/acceptance/phase0_live_transcription_security.sql
- API authentication and signed-storage tests
- Android SessionManagerTest, Phase1To3AuthHardeningTest and AudioLinkStoreSecurityTest
- Web authenticated Playwright acceptance
- iOS scripts/validate_security.py

## Validation still requiring deployment-owner evidence
Repository implementation does not prove provider or production configuration. Before production security sign-off, the deployment owner must attach or verify:
1. Supabase project region and provider evidence for encryption at rest covering database volumes, Storage objects and backups.
2. Backup/PITR encryption and retention configuration.
3. API and Storage TLS certificate validity and supported protocol configuration.
4. The deployed bucket privacy and Storage policy catalog compared with checked-in migrations.
5. Whether customer-managed keys are available/enabled on the subscribed plan; do not represent provider-managed encryption as customer-managed encryption.
6. Production access review: named human/service principals, least privilege, MFA/SSO where available, and removal of stale access.

No production data, secrets, keys, provider settings, billing plan or deployment configuration are changed by this implementation. No key rotation or destructive credential recovery is initiated. If customer-managed keys are unavailable on the current plan, record that as a residual risk rather than claiming a key-management control that is not present.

## Completion boundary
- **Implementation:** source controls, platform session protections, least-privilege/RLS migrations, reusable two-owner acceptance, expanded security catalog checks, CI wiring and runbook are committed.
- **Validation:** CI execution, local/non-production adversarial acceptance, deployed Supabase configuration, provider encryption/TLS/backup evidence and production access review are recorded separately. These validation gates do not reduce the implementation-completion percentage.


## Production acceptance evidence — 2026-12-25
Executed read-only catalog checks and a transaction-scoped two-owner acceptance against the connected production project **Whisper** (region `ap-south-1`). The test identities were selected internally from existing Auth users; their identifiers were not returned or recorded. All synthetic rows were created inside one transaction and the transaction was rolled back.

Observed results:
- 73 public tables inspected; **0** public tables without RLS.
- **0** public tables with direct `anon` table privileges.
- **0** authenticated privileges on the four server-owned queue tables (meeting notes, assistant jobs/chunks and local inference).
- `meeting-audio` bucket exists and is private.
- **0** public/authenticated Storage SELECT, UPDATE, DELETE or ALL policies on `storage.objects`.
- Worker-function ACL inspection: the inspected queue functions deny EXECUTE to `anon` and `authenticated`, and grant EXECUTE to `service_role`.
- Live two-owner transaction tests passed: owner A could read its own meeting/transcript/artifact/transcription job; owner B could not read or update those records; cross-owner meeting insertion was rejected; authenticated direct Storage reads returned no rows; owner A could insert within its own `live/<uid>/...` namespace; owner B's cross-owner namespace upload was rejected; anonymous meeting access was denied.
- Database connection telemetry reported TLS 1.3 with `TLS_AES_256_GCM_SHA384`.

The transaction was rolled back. A follow-up lookup confirmed the initial fixture row was absent. No persistent production data or configuration was changed by these acceptance checks.

### Remaining provider/account-level evidence
Database-side TLS and access controls are confirmed above. Provider-managed encryption-at-rest, backup/PITR encryption and retention, external API/Storage endpoint TLS configuration, and production human-access review are not fully attestable through the SQL connection alone. Keep these as deployment/provider evidence, not unfinished repository implementation.

### Separate Supabase Auth advisory
The Supabase security issue feed reports **Leaked Password Protection Disabled**. This is a separate Auth configuration hardening item; it was not changed as part of P1-28 acceptance.
