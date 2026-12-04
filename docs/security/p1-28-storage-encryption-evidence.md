# P1-28 storage encryption evidence checklist

This document separates repository-verifiable controls from provider-level evidence. Passing local RLS tests does not prove encryption at rest, and a private bucket does not by itself prove object-path isolation.

## Repository-verifiable controls

- The `meeting-audio` bucket is expected to be private.
- Direct authenticated Storage object reads/writes are intentionally unavailable. Clients obtain short-lived signed URLs through owner-authenticated API endpoints; the API verifies the owner and meeting before using its service-role Storage client.
- The P1-28 local acceptance seeds synthetic objects for two owners and verifies that neither authenticated identity can directly read either object's path, that authenticated object-path moves are denied, and that the service role retains the Storage privileges required by the API.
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
