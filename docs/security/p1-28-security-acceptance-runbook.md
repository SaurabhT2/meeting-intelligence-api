# P1-28 security acceptance runbook

## Scope
Authentication, user isolation, encryption and Supabase Row-Level Security (RLS) across API, Android, Web, iOS and Supabase.

## Source-confirmed controls
- API bearer authentication validates Supabase JWT signature via project JWKS, audience, issuer, expiry and subject (app/core/auth.py).
- Core meeting, transcript, artifact and transcription-job tables have RLS enabled with owner predicates in USING and WITH CHECK (the W02/W03 migrations).
- Least-privilege grants revoke public/anon/authenticated defaults before granting authenticated and service-role DML subject to RLS.
- Private audio objects are accessed through owner-authenticated API operations and short-lived signed URLs; do not add direct authenticated read/update/delete Storage policies.
- Server-only queue tables intentionally have no authenticated policy and must remain service-role-only.
- Android stores sessions and PKCE verifier using AES-GCM with a non-exportable Android Keystore key (KeystoreBox/SecureSessionStore).
- Web uses the Supabase SDK session lifecycle. iOS stores sessions in Keychain with device-only accessibility.
- OAuth provider credentials are stored in Supabase Vault and are not returned to clients.

## Automated acceptance
Run the new SQL suite only against isolated local/non-production Supabase with two synthetic auth.users identities. Supply their UUIDs explicitly:

    psql "$NON_PROD_DATABASE_URL" -v owner_id="$OWNER_UUID" -v other_owner_id="$OTHER_UUID" -f tests/acceptance/p1_28_security.sql

The SQL suite is not a plain `supabase test db --local` invocation because it requires the two explicit identity variables. It checks RLS on critical user-owned tables, anonymous access denial, service-only queue access, private audio bucket policy, positive owner access, forged-owner insert denial, cross-owner read/update denial and cross-owner live audio path denial.

Existing suites remain required:
- tests/acceptance/phase0_4_supabase.sql
- tests/acceptance/phase0_live_transcription_security.sql
- API authentication and signed-storage tests
- Android SessionManagerTest, Phase1To3AuthHardeningTest and storage-security tests
- Web authenticated Playwright acceptance
- iOS scripts/validate_security.py

## External evidence gates (not provable by repository tests)
The deployment owner must attach evidence for the target Supabase project and production API domain:
1. Project region and provider attestation for encryption at rest covering database volumes, Storage objects and backups.
2. Backup/PITR encryption and retention configuration.
3. API and Storage TLS certificate validity and supported protocol configuration.
4. Actual deployed bucket privacy and Storage policy catalog compared with migrations.
5. Whether customer-managed keys are available/enabled on the subscribed plan. Do not represent provider-managed encryption as customer-managed encryption.
6. Production access review: named human/service principals, least privilege, MFA/SSO where available, and removal of stale access.

No production data, secrets, keys, billing plan or deployment settings are changed by this PR. No key rotation or destructive credential recovery is initiated. If customer-managed keys are unavailable on the current plan, record that as an explicit residual risk rather than inventing a key-rotation implementation.

## Definition of done
P1-28 may be marked 100% only when CI passes the new SQL suite and existing platform security suites; local/non-production two-user adversarial acceptance passes; the deployment owner supplies encryption/TLS/backup/access evidence; production configuration is inspected read-only and reconciled with source; and any plan-limited residual risk is explicitly accepted by the release owner.

Repository implementation and production security sign-off are separate gates.
