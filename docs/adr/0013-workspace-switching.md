# ADR-0013: In-session workspace switching

- Status: Accepted
- Date: 2026-12-21
- Owners: Backend/API Engineer, Frontend Engineer

## Context

Users can already belong to multiple organizations (`GET /api/v1/auth/me`, Settings → Workspaces) and create new ones, but switching required signing out and logging back in with the workspace slug. Sessions are bound to one `organization_id` so every repository query stays tenant-scoped.

## Decision

- Add `POST /api/v1/auth/switch-organization` with body `{"organization_slug": "..."}` (session cookie + CSRF required; API keys rejected with `403 permission_denied`).
- `AuthService.switch_organization`:
  - Requires an active browser session (`auth_type == "session"`).
  - Resolves the target organization by slug and verifies the user has a membership; unknown workspaces and non-member workspaces both return `404 not_found` to avoid existence disclosure.
  - Updates the existing server-side session row's `organization_id` via new repository method `switch_session_organization(session_id, organization_id)`; the session token, expiry and CSRF token are unchanged. If the target is already current it is idempotent.
  - Records `auth.workspace_switched` in the target workspace audit log with `{"from": old_slug, "to": new_slug}` (no secrets or tokens).
  - The next request's principal is rebuilt from the session row + target organization membership, so role/permissions and every tenant-scoped query immediately follow the target workspace.
- Frontend:
  - `SidebarWorkspaceSwitcher` replaces the static workspace name when a session user has multiple memberships: opens a dropdown listing memberships with roles and switches in place (`POST` then navigate to `/overview` and refresh server components).
  - Settings → Workspace lists each membership with a `Switch` button for non-current workspaces; `CreateOrganizationForm` refreshes the server data after creation so the new workspace appears immediately with a Switch button.
  - API-key sessions and single-membership users keep the static workspace display.
- **Workspace rename**: `PATCH /api/v1/workspace` with `{"name": "..."}` (session or API key with `organization:write`, i.e. OWNER; CSRF-protected) trims and validates the name to 1–120 characters, updates only the display name (the slug stays immutable so sessions, workspace selection and links keep working), treats an identical name as a no-op, writes a `workspace.renamed` audit event with `{from, to}` and returns the updated `WorkspaceOut`. Settings → Workspace exposes a rename form to OWNERs and a read-only explanation to other members.
- No database migration is required (existing `sessions.organization_id` column is updated).

## Alternatives considered

- Issue a brand-new session token/cookie on switch: unnecessary token churn; updating the existing row keeps CSRF/cookie semantics intact and is auditable.
- Client-side workspace header/query parameter: rejected — would require tenant context on every endpoint and weaken server-side scoping.
- Put target organization id in JWT/cookie: rejected — sessions are opaque server-side rows; server-side lookup is authoritative.

## Consequences

- Switching workspaces preserves the login session and updates data across all pages on refresh; the target workspace's role determines permissions immediately (e.g. OWNER in one workspace, VIEWER in another).
- Audit trail records switches per workspace; old workspace sessions cannot access data after switch because principal is derived from the updated row.
- OpenAPI snapshot/TS client regenerated with the new endpoint and `SwitchOrganizationRequest` schema.

## Validation

`tests/integration/test_auth_api.py::test_workspace_creation_switching_and_isolation` (creation, CSRF requirement, switch response, resource isolation, audit event, unknown workspace 404, non-member 404, API key 403, idempotent switch), `tests/integration/test_workspace_retention_export.py::test_workspace_rename_permissions_validation_and_audit` (trim/validation, immutable slug, audit, no-op duplicate, ADMIN denied) and Playwright flows `create a workspace and switch workspaces without signing out` and `rename the workspace from settings and restore it`.
