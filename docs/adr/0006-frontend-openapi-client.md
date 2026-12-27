# ADR-0006: Next.js dashboard with generated OpenAPI client and runtime API proxy

- Status: Accepted
- Date: 2026-11-10
- Owners: Frontend Engineer, System Architect

## Context

The dashboard must show real backend state, keep API types in sync without a hand-maintained duplicate layer, support both server-rendered read pages and interactive client views, and work unchanged whether run via `pnpm dev`, standalone build or Docker Compose.

## Decision

- **Next.js 16 App Router + React 19 + strict TypeScript** with Tailwind CSS v4 and shadcn-style components built on Radix primitives. Geist Sans/Mono are bundled through the `geist` font package (no network fetch at build time).
- **Server components** fetch read models through `lib/api/server.ts`, forwarding the incoming cookies to `DATASENTINEL_API_INTERNAL_URL` with `cache: 'no-store'`; `401` triggers `redirect('/login')`.
- **Generated client**: `scripts/export_openapi.py` writes `apps/web/lib/api/openapi.json`; `openapi-typescript` generates `lib/api/schema.d.ts`; `openapi-fetch` wraps calls and injects `X-CSRF-Token` from `ds_csrf` on mutations. A contract test asserts the committed snapshot matches the live FastAPI schema, and CI regenerates the TS client and fails on drift.
- **Runtime reverse proxy**: `/api/backend/[...path]` is a Next Route Handler that forwards requests (including multiple `Set-Cookie` headers) to `DATASENTINEL_API_INTERNAL_URL` at request time. This was chosen over `next.config` rewrites because rewrites are evaluated at build time, which would bake a container-hostname API URL into images.
- **State & tables**: TanStack Query for client-side tables and mutations; TanStack Table for the assets table; Recharts for the overview timeline and profile histogram; CodeMirror 6 (lazy-loaded, client-only) for YAML contract authoring.
- **Standalone output** (`output: 'standalone'`) for a small Docker runtime image; static assets are copied next to `server.js`.

## Alternatives considered

- Hand-written fetch wrappers + TS interfaces: faster initially but duplicates schemas and drifts.
- Static export / SPA: loses cookie-friendly server rendering and simpler auth redirects.
- Build-time rewrites: rejected due to container-hostname coupling.

## Consequences

- Any API schema change requires `make generate-api` (snapshot + TS types) and committing both artefacts.
- Node 22 LTS is used (supported by Next 16); a Node 26 compatibility job can be added once the toolchain is validated (see specification §4.2).
- Playwright E2E runs against the standalone server with seeded demo data.

## Validation

`pnpm --filter web typecheck`, `lint`, `test` (Vitest), `build`, and `e2e` (28 Playwright tests across auth, password rotation, display-name update, workspace rename, source testing plus SQLite source registration/discovery/editing, asset metadata editing, scoped API key lifecycle, starter contract authoring, CodeMirror edits/versioning/status toggles and contract runs, incidents, profile explorer, lineage, dbt ingestion, notification providers, workspace switching/retention, invitations, navigation and mobile). OpenAPI drift is enforced by `tests/contract/test_openapi_snapshot.py` and CI.
