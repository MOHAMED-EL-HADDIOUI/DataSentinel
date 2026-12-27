# ADR-0015: Member invitations with single-use hashed tokens

- Status: Accepted
- Date: 2026-12-21
- Owners: Backend/API Engineer, Security Engineer

## Context

Workspace owners previously had to create member accounts with a temporary password chosen by the creator (`POST /api/v1/members`). Inviting teammates by email — where each person sets their own password — is the expected onboarding flow and avoids sharing plaintext passwords out-of-band.

## Decision

- New `invitations` table (`b4d7e2f8a1c9`): organization (FK cascade), email, role, `token_hash` (unique), created_by, expires_at, accepted_at, revoked_at, created_at, plus a partial unique index guaranteeing at most one pending invitation per (organization, email). The plaintext token (256-bit `secrets.token_urlsafe(32)`) is returned **once** in the creation response and never stored or logged.
- API (`apps/api/datasentinel_api/routes/v1/auth.py` → `AuthService`):
  - `POST /api/v1/invitations` (`members:write`): validates email, role rank (cannot grant above own role; only OWNER grants OWNER), and expiry 1–30 days (default 7). Duplicate pending invitations and existing members are `409`. Audit `invitation.created` records email/role/expiry only. If SMTP is configured, a best-effort email with the accept link is sent (`email_sent` in the response); failure never fails creation because the creator also receives the one-time link.
  - `GET /api/v1/invitations` (`members:read`): metadata only, no tokens.
  - `DELETE /api/v1/invitations/{id}` (`members:write`): revokes a pending invitation (`204`); accepted/unknown invitations are `404`.
  - `POST /api/v1/invitations/accept` (rate-limited 10/min/IP): resolves an optional session/API-key principal.
    - Signed-in session user: email must match the invitation; membership is added with the invited role, the invitation is atomically marked accepted (conditional update), the existing session is switched into the target workspace, and the standard `AuthResponse` is returned (cookies unchanged).
    - No session: `display_name` + password are required; a new user + membership are created, the invitation is marked accepted, and a fresh session is issued (`AuthResponse` + cookies).
    - API-key principals, wrong-email sessions, expired/revoked/used/unknown tokens are rejected (`403`/`422`) without disclosing workspace existence beyond the token holder's knowledge.
- UI: Settings → Members gains an invitations panel (create form with role/expiry, one-time link display with copy button, status list with revoke). `/accept-invite?token=…` is a public page that either joins the signed-in session or creates the account, then routes to `/overview`.

## Alternatives considered

- Returning the temporary password by email (status quo): rejected — worse security and UX; users must choose their own credentials.
- JWT invitation tokens: rejected — opaque hashed tokens are revocable and single-use with simpler server-side state.
- Reusing `sessions` table for invite tokens: rejected — invites have different lifecycle (revoke/expire/accept) and must not authenticate before acceptance.

## Consequences

- Direct member creation (`POST /api/v1/members`) remains for administrative provisioning; invitations are the preferred teammate flow.
- Migration is additive (new table) and reversible (table dropped on downgrade; pending invitations are lost).
- SMTP invitation emails require server SMTP env config; without it creators share the one-time link out-of-band (documented in UI copy).
- Workspace export includes invitation metadata (never `token_hash` or plaintext tokens), and hourly retention purges remove invitations expired, accepted or revoked more than 30 days ago.

## Validation

`tests/integration/test_invitations.py` (lifecycle + single-use, token never listed/audited, duplicates/validation, revoked/expired rejection, wrong-email rejection, session join with workspace switch, role-grant rules, viewer/API-key denials), Alembic upgrade/downgrade on a fresh database, and a Playwright flow that creates an invitation in Settings and accepts it as a new user.
