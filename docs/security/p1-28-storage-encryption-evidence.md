# P1-28 storage encryption evidence checklist

This document separates repository-verifiable controls from provider-level evidence. Passing local RLS tests does not prove encryption at rest, and a private bucket does not by itself prove object-path isolation.

## Repository-verifiable controls

- The `meeting-audio` bucket is expected to be private.
- Authenticated object access is scoped to the first path segment matching the authenticated owner ID.
- The local Phase 0 security acceptance verifies the bucket is private.
- The P1-28 owner-isolation acceptance now seeds synthetic Storage objects for two owners and checks owner-path visibility, foreign-path denial, and rejection of moving an object outside its owner namespace.
- P1-21 meeting deletion validates every service-role deletion path against the authenticated owner namespace and rejects absolute, backslash, empty-segment, dot-segment and parent-traversal paths.
- API clients use HTTPS endpoints; runtime TLS verification and certificate behavior still need environment-level evidence.

## Provider-level evidence still required

Do not mark encryption acceptance complete until the deployment owner supplies or verifies:

1. Supabase project region and the provider's current encryption-at-rest statement for database volumes, Storage objects and backups.
2. Any customer-managed-key configuration, key ownership, rotation and revocation controls (if enabled or contractually required).
3. TLS configuration for API and Storage endpoints, including certificate validity and minimum supported protocol policy.
4. Backup and point-in-time recovery encryption controls and retention configuration.
5. The deployed bucket policy and Storage RLS policy catalog from the target non-production project, compared with the checked-in migrations.

## Acceptance boundary

- CI uses local Supabase and synthetic identities/objects only.
- No production database, Storage object, key or provider setting was inspected or changed.
- Repository tests establish application-level authorization behavior; they cannot independently attest to the cloud provider's physical or managed encryption implementation.
- Keep deployment and production security sign-off as separate gates.
