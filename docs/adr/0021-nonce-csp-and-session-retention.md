# ADR-0021: Nonce-based strict CSP for the dashboard and stale-session cleanup

- Status: Accepted
- Date: 2026-12-21
- Owners: Backend/API Engineer, Frontend Engineer, Security Engineer

## Context

The dashboard originally shipped without a Content-Security-Policy, then with a static `'unsafe-inline'` script policy (workable for Next.js standalone output). Injected-script/XSS defense in depth calls for a nonce policy. Separately, expired/revoked session rows accumulated forever, even in workspaces without a retention policy.

## Decision

- **Nonce CSP (web)**: `apps/web/middleware.ts` generates a per-request nonce (`btoa(crypto.randomUUID())`), sets request headers (`x-nonce`, request CSP) and the response `Content-Security-Policy` with `script-src 'self' 'nonce-…' 'strict-dynamic'` (plus `'unsafe-eval'` only in development for HMR). Next.js applies the nonce to its inline bootstrap scripts automatically (verified: response header nonce == inline script nonces). Static config headers (nosniff/frame/referrer/permissions/COOP) remain in `next.config.ts`; the CSP entry moved out of static headers because it is per-request. Matcher excludes `api`, `_next/static`, `_next/image`, favicon/icon and prefetch requests.
- **API CSP** unchanged from the previous hardening: JSON responses carry `default-src 'none'; frame-ancestors 'none'; sandbox` (interactive docs exempt in development).
- **Stale-session retention**: every hourly purge now also deletes sessions expired or revoked more than 30 days ago (`stale_sessions` cutoff always applied, independent of workspace retention settings). Counts flow through the existing `workspace.retention_purged` audit event.

## Alternatives considered

- Static `'unsafe-inline'` CSP (previous state): simpler, but inline script injection is not constrained by a nonce.
- Hash-based (`'sha256-…'`) script policy: brittle across builds/RSC payloads; nonces are the supported Next.js pattern.
- Tying session cleanup to a retention setting: rejected — session rows are operational garbage with no audit value once expired/revoked for 30 days.

## Consequences

- Production script policy no longer allows arbitrary inline scripts; `style-src 'unsafe-inline'` remains (Next/font inline styles), documented as the residual.
- Middleware adds a per-document-request edge invocation; API/proxy/static routes are excluded.
- Session table growth is bounded even for workspaces that never configure retention.

## Validation

Live header/body nonce equality check on `/login`; full Playwright suite (28 tests incl. login, CodeMirror contract flows, dialogs) passes under the nonce policy; `tests/integration/test_workspace_retention_export.py` extended with a backdated stale-session purge assertion.
