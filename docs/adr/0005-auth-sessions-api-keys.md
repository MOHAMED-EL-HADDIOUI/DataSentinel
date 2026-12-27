# ADR-0005: Session cookies, double-submit CSRF and scoped API keys

- Status: Accepted
- Date: 2026-11-10
- Owners: Backend/API Engineer, Security Engineer

## Context

The dashboard is browser-based while CI, CLI and integrations use machine credentials. The chosen strategy must be simple to reason about, safe against XSS/CSRF classes, revocable, and testable without mixing multiple auth patterns.

## Decision

- **Browser sessions**: opaque random 256-bit tokens stored as SHA-256 hashes in `sessions` with `expires_at`, `revoked_at` and an `organization_id`. The raw token is delivered in an `HttpOnly; SameSite=Lax; Path=/` cookie (`ds_session`, `Secure` when `PUBLIC_BASE_URL` is HTTPS). Logout revokes the session row immediately. A readable `ds_csrf` cookie carries a random token; cookie-authenticated mutating requests must echo it in `X-CSRF-Token` (constant-time comparison). The Next.js client and dashboard read the cookie and send the header automatically.
- **API keys**: `ds_` + 40 random alphanumeric characters; only a 12-character lookup prefix and SHA-256 hash are stored. Keys are bound to one organization, carry a role (capped by the creator's role), explicit scopes (`*` or permission strings such as `assets:read`, `lineage:write`), optional expiry, and can be revoked. Last-used timestamps are updated lazily. The full key is returned exactly once at creation.
- **Authorization** combines role permissions with API-key scopes in `application/access.py`; every use case calls `require_permission`, and every repository query is scoped by `organization_id`.
- **Passwords** are hashed with scrypt (N=2^14, r=8, p=1, 16-byte random salt) and verified in constant time; unknown emails verify against a dummy hash to reduce timing differences.
- **Self-service password change**: `POST /api/v1/auth/change-password` (session auth only, CSRF-protected, rate-limited 10/min per user) verifies the current password, requires the new password to differ and satisfy the same password policy, updates the scrypt hash, revokes every other unexpired session for the user while keeping the current session, and writes `auth.password_changed` audit metadata (`revoked_sessions`) without any password material. Settings → Workspace exposes a Change password form when signed in with a session; API keys receive `403 permission_denied`.
- **Self-service profile**: `PATCH /api/v1/auth/me` (session auth only, CSRF-protected) updates the caller's display name (trimmed, 1–120 characters), returns the refreshed `MeResponse`, and writes `auth.profile_updated` audit metadata. Identical names are a no-op and API keys receive `403 permission_denied`. Settings → Workspace exposes the form; email addresses remain immutable in this release.
- **Workspace switching**: a login may specify `organization_slug`; sessions are scoped to one workspace at a time. Creating a workspace makes the creator its OWNER; the UI explains that signing in with the new slug switches workspace.
- **Local-first bootstrap**: `POST /auth/bootstrap` creates the first organization + OWNER only while no users exist; afterwards it returns 409.

## Alternatives considered

- JWT access/refresh tokens: requires key management, rotation and revocation lists for little benefit in a single-backend deployment. Opaque server-side sessions give immediate revocation.
- Storing API keys in plaintext or reversibly encrypted: rejected; SHA-256 is sufficient for high-entropy keys and limits blast radius of a database leak.
- CSRF via SameSite alone: insufficient for defense in depth; double-submit token adds explicit protection.

## Consequences

- Every API instance shares the sessions table (no sticky sessions needed).
- Rate limiting for `/auth/login` and `/auth/bootstrap` uses an in-process sliding window (10/min/IP); multi-instance deployments should enforce limits at the gateway or swap the limiter for Valkey.

## Validation

`tests/unit/test_domain.py`, `tests/unit/test_security_units.py`, `tests/integration/test_auth_api.py` and `tests/security/test_api_security.py` cover hashing, cookie attributes, CSRF rejection, API-key scopes/roles/revocation, bootstrap conflicts, rate limits, self-service password rotation (wrong/short/unchanged rejection, sibling-session revocation, API-key denial, secret-free audit), display-name updates (trimming, validation, audit no-op, API-key denial) and unauthenticated access.
