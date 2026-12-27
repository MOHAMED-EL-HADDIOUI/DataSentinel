# ADR-0022: Direct asset metadata updates with a dedicated write permission

- Status: Accepted
- Date: 2026-12-22
- Owners: Backend/API Engineer, Data Platform Engineer, Frontend Engineer

## Context

Assets are discovered from sources and carried metadata (`owner`, `tags`, `description`) is copied from contract `asset` blocks when a contract is created or updated (ADR-0003). Catalog curators need to fix ownership, add taxonomy tags or describe an asset without editing a contract YAML document and publishing a new immutable contract version (which would also imply check re-validation and a version bump).

## Decision

- Add `Permission.ASSETS_WRITE = "assets:write"` granted to `OWNER`, `ADMIN` and `DATA_ENGINEER` (not `ANALYST` or `VIEWER`). API keys must hold both the role and an explicit scope or `*`.
- Add `PATCH /api/v1/assets/{asset_id}` (session + CSRF or API key) returning the updated `AssetOut`. The request body accepts any subset of:
  - `owner`: nullable string, trimmed; blank/`null` clears; max 128 characters.
  - `tags`: nullable list of strings; trimmed, blank entries rejected, deduplicated preserving order, max 32 tags of 1–64 characters each; empty list/`null` clears.
  - `description`: nullable string, trimmed; blank/`null` clears; max 2000 characters.
  - Unknown fields are rejected (`extra="forbid"`). An empty body or values identical to current metadata is a no-op that writes no audit event.
- Store metadata through an org-scoped repository method `update_asset_metadata(organization_id, asset_id, owner, tags, description, now)` that sets all three fields explicitly (including clearing) and returns the updated asset. Contract publishing continues to pass merged values so fields omitted by a contract preserve existing metadata; saving a contract still syncs its `asset` block onto the asset.
- Write an `asset.metadata_updated` audit event (`target_type: asset`, safe metadata `{field: {from, to}}` only for changed fields) in the same transaction as the update.
- Dashboard: the asset overview Details card exposes an **Edit metadata** dialog (owner, comma-separated tags, description) that calls the endpoint, shows inline API errors, toasts and refreshes the server-rendered page. The button renders only for `assets:write`; authorization remains enforced server-side.
- SDK & CLI: `AssetsAPI.update_metadata(asset_id, owner=…, tags=…, description=…)` sends only supplied fields (sentinel distinguishes omission from explicit clearing); `datasentinel assets update <name|id>` supports `--owner/--clear-owner`, `--tags/--clear-tags` (comma-separated) and `--description/--clear-description`, rejects conflicting flags, resolves assets by qualified name with optional `--source`, and returns the updated asset.

## Alternatives considered

- Publish a contract version to change metadata: rejected — couples catalogue curation to check definitions, requires contract write access and pollutes immutable version history.
- Reuse `contracts:write` for the asset endpoint: rejected — asset curation is a distinct capability; a dedicated `assets:write` permission keeps the RBAC matrix and API-key scopes precise.
- Treat `null` as “leave unchanged”: rejected — PATCH with explicit `null` is the natural way to clear optional metadata; omission already means unchanged.
- Hard-delete metadata on blank input without validation: rejected — trims/normalizes first, then clears deterministically and records the transition.

## Consequences

- No database migration is required (`data_assets.owner/tags/description` already exist).
- Direct metadata edits do not modify contracts. Later contract saves still apply their `asset` block onto the asset, so the latest contract write wins for fields it specifies; unspecified contract fields keep the curated values.
- OpenAPI snapshot and generated TypeScript client are regenerated (60 paths, 80 schemas).
- Audit events contain only catalogue metadata, never raw rows or secrets.

## Validation

`tests/unit/test_domain.py` (DATA_ENGINEER has `assets:write`; ANALYST does not), `tests/integration/test_sources_assets.py::test_asset_metadata_update_permissions_validation_and_audit` (CSRF, unknown fields, length/tag validation, trim/dedupe, search by owner, audit from/to, no-op duplicate, partial update, explicit clearing, missing 404, ANALYST 403, API-key scope enforcement, successful write key) and `::test_tenant_isolation_between_organizations` (cross-workspace PATCH → 404). Frontend: Vitest `apps/web/tests/asset-metadata-form.test.tsx` and Playwright `edit asset metadata from the asset overview and restore it`. SDK/CLI: `tests/unit/test_sdk_client.py` (`assets.update_metadata` partial/clear payloads, `auth.update_profile`, `auth.change_password`) and `tests/unit/test_cli_flows.py` (`assets update` set/clear, mutual-exclusion, empty and missing-asset errors).
