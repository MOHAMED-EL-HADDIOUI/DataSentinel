# ADR-0014: Per-workspace retention policies and secret-free workspace export

- Status: Accepted
- Date: 2026-12-21
- Owners: Backend/API Engineer, Data Platform Engineer

## Context

Run history, profiles, metric observations, resolved incidents, audit events and published outbox rows grow without bound in long-lived workspaces. Operators need predictable retention without deleting catalogue data, open incidents or in-flight work. They also need a portable, auditable workspace export that never contains credentials.

## Decision

- Store per-workspace retention in `organizations.settings_json.retention` (new JSONB column with server default `{}`; migration `7f3a9c1e5b20`). Missing/null means keep forever.
  - Keys: `completed_runs_days`, `published_outbox_days`, `asset_profiles_days`, `metric_observations_days`, `resolved_incidents_days`, `audit_events_days` — each `null` or an integer 1–3650 days; audit retention additionally requires at least 30 days.
  - `WorkspaceService` (`packages/application/datasentinel_application/workspace.py`) is the only writer: updates are partial (provided keys replace, explicit `null` clears), validated, merged with existing settings, persisted via `update_organization_settings`, and audited (`workspace.retention_updated`, metadata contains only the retention mapping).
- Authorization:
  - `GET /api/v1/workspace` requires `organization:read`.
  - `PATCH /api/v1/workspace/retention` requires `organization:write` (OWNER only by the RBAC matrix).
  - `GET /api/v1/workspace/export` requires `audit:read` (OWNER/ADMIN) and is rate-audited like other sensitive reads.
- Purging runs hourly in the worker (`purge_retention` beat task, Valkey lock, one active purge at a time) over **all** organizations:
  - Repository `purge_organization_data` deletes only: terminal runs whose `finished_at`/`created_at` is older than the cutoff (clearing plain-string `current_run_id`/`run_id` references first; check results cascade), published outbox events older than their cutoff, asset profiles, metric observations, **resolved** incidents older than their cutoff (events/deliveries cascade), and audit events older than their cutoff.
  - Independent of the configurable windows, every purge also removes sessions expired or revoked more than 30 days ago and invitations expired, accepted or revoked more than 30 days ago.
  - Catalogue data (sources, assets, contracts/checks, members, notification channels), queued/running runs, unpublished outbox events, pending unexpired invitations and open/acknowledged incidents are never deleted.
  - Each org with deletions records `workspace.retention_purged` (metrics counts + effective retention, no payloads/secrets) in the same transaction.
- Export (`GET /api/v1/workspace/export?limit=500`, 1–5000) returns a versioned JSON document (`format: datasentinel-workspace-export`, `version: 1`) with organization, effective retention, members, invitation metadata, data sources, assets, contracts (including current version/checks), runs, incidents, notification channels and audit events, plus counts and a `truncated` flag. Serialization recursively strips banned keys (`secret_encrypted`, `key_hash`, `password_hash`, `token_hash`, signing secrets, routing keys) and adds `has_secret` booleans for sources/channels so consumers can tell credentials exist without receiving them.
- UI: Settings → Workspace shows a retention form (days or empty = keep indefinitely, OWNER-only editing) and an Export button producing `datasentinel-workspace-export.json`. Shorter metric-observation retention narrows anomaly lookback windows; this is documented in the form hint.

## Alternatives considered

- Global environment-variable retention only: rejected — workspaces have different compliance/audit needs, and per-org settings keep the worker task simple (no global surprise deletion).
- Deleting data in the API request (synchronous purge endpoint): rejected — unbounded deletes belong in the durable worker with locks and audit.
- CSV export of a single table: rejected for workspace export — operators need a coherent snapshot; JSON matches API shapes and is trivially convertible to CSV downstream.

## Consequences

- New migration is additive and reversible (`settings_json` dropped on downgrade; retention settings are lost on downgrade by design).
- OpenAPI snapshot and TS client regenerated (`WorkspaceOut`, `RetentionOut`, retention update/export endpoints).
- Audit retention below 30 days is impossible via the API, protecting the audit trail from accidental near-total deletion; OWNERS can still disable audit retention entirely (null).

## Validation

`tests/unit/test_workspace_retention.py` (normalization, validation bounds, cutoff mapping, export truncation for sources/channels), `tests/integration/test_workspace_retention_export.py` (defaults, OWNER-only updates, analyst/viewer denials, secret-free export, backdated purge deletes only expired terminal/resolved data while recent/open data survives), Alembic upgrade on the live database and a fresh-database downgrade/upgrade round-trip, plus Playwright retention-save + export-download flow.
