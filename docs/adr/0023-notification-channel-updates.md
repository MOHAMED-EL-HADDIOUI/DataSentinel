# ADR-0023: Partial notification channel updates with secret rotation and a settings edit dialog

- Status: Accepted
- Date: 2026-12-22
- Owners: Backend/API Engineer, Security Engineer, Frontend Engineer

## Context

Notification channels could previously be created, enabled/disabled (`PATCH {"enabled": ...}`), tested and deleted. Fixing a renamed owner team, changing a webhook destination, updating email recipients or rotating/clearing a stored Slack signing secret, Teams action token or PagerDuty routing key required deleting and recreating the channel. There was also no single-channel `GET` endpoint and no SDK/CLI surface for channel lifecycle management.

## Decision

- Extend `ChannelUpdate` with `ConfigDict(extra="forbid")` and optional `name`, `enabled`, `config` and `secret`. `PATCH /api/v1/notification-channels/{channel_id}` calls `NotificationService.update_channel(...)` with `body.model_dump(exclude_unset=True)` so omitted fields are unchanged; explicit `null` for `secret` clears an optional stored secret. The existing `{"enabled": bool}` body remains valid.
- Add `GET /api/v1/notification-channels/{channel_id}` (`notifications:read`), returning `ChannelOut` with `config_safe_json` only and never stored secrets.
- Channel `type` is immutable. Unknown fields (including `type`) are rejected with `request_validation_failed`; switching providers requires creating a new channel. Channel names are trimmed, required and limited to 120 characters; duplicate names return `409 conflict` via the existing `(organization_id, name)` unique constraint.
- Configuration and secret handling reuse the creation validators in `NotificationService`:
  - `config` replaces the stored safe configuration after type-specific validation (`WEBHOOK`/`SLACK`/`TEAMS` outbound `url` with `validate_outbound_url` SSRF policy, `EMAIL` normalized ≤20 recipients, `PAGERDUTY` optional `events_url` with SSRF policy and no `routing_key` in config).
  - `secret` validates per type exactly like creation: `WEBHOOK`/`SLACK` optional `signing_secret`, `TEAMS` optional `action_token`, `PAGERDUTY` required non-empty `routing_key`, `EMAIL` rejects secrets. `secret: null` clears optional secrets; clearing a PagerDuty routing key fails validation because PagerDuty requires one. Omitting `secret` preserves the existing encrypted ciphertext.
  - Stored secrets remain Fernet ciphertext in `secret_encrypted`; they never appear in API responses, errors or audit events. Audit metadata (`notification_channel.updated`, single event per effective update) records only `{changes: {...}}` with safe descriptions: name from/to, enabled from/to, config changed key names, and `secret: "rotated" | "cleared"` — never URLs, recipient addresses, tokens or plaintext.
- No-op updates (empty body or values identical to current state) return the existing channel and write no audit event. Updating uses one org-scoped repository method (`update_channel`) in the same transaction as the audit event; it returns `None` for missing/cross-tenant channels and translates unique-name `IntegrityError` to `ConflictError`.
- Settings → Notifications adds an **Edit** action per channel opening `ChannelEditDialog`:
  - Prefills current name and safe config fields; channel type is displayed read-only.
  - Type-specific fields: URL for webhook/Slack/Teams, comma-separated recipients for email, optional Events API URL for PagerDuty, and a blank password input for secret rotation. Blank secret keeps the stored secret; an explicit **Remove stored …** checkbox sends `secret: null` for optional WEBHOOK/SLACK/TEAMS secrets. PagerDuty requires entering a new routing key only when rotating.
  - Shows inline validation/API errors, toasts success, closes and calls `router.refresh()`. Inline edit errors never clear the form.
- SDK & CLI parity:
  - SDK `NotificationsAPI` (`list`, `get`, `create`, `update` with an `UNSET` sentinel so omitted fields are not sent and `secret=None` clears, `test`, `delete`, `deliveries`) plus exported `NotificationChannel`, `NotificationDelivery` and `ChannelTestResult` models.
  - CLI `datasentinel notifications list|show|add|update|test|delete`. Targets resolve by channel name or UUID. Secrets are read only from environment variables (`--secret-env`), never command-line arguments; `--enable/--disable`, `--name`, `--url`, `--recipients`, `--events-url/--clear-events-url`, `--secret-env/--clear-secret` map to partial updates with client-side conflict/type validation and exit code 2 for usage errors; `test` exits 3 when the stored-config dispatch fails.

## Alternatives considered

- Delete-and-recreate workflow in the UI: rejected — loses creation history, breaks audit continuity and risks leaving a window with no alerting channel when rotation fails.
- Reusing `PUT` with full replacement semantics: rejected — callers would need to resend all fields and could accidentally drop an existing secret; partial `PATCH` matches the asset metadata update pattern (ADR-0022).
- Returning or allowing secret reads to compare rotation values: rejected — secrets are write-only; re-encrypting a supplied secret is treated as rotation even if plaintext matches.
- Allowing channel type changes in-place: rejected — payload validation, secret key names and delivery adapters are type-specific; recreating is explicit and safer.
- Accepting secrets as CLI flags: rejected — shell history/process listings would expose them; `--secret-env` matches `source add` credential handling.

## Consequences

- No database migration is required; `notification_channels` already has `name`, `config_safe_json`, `secret_encrypted`, `enabled` and `updated_at`.
- OpenAPI snapshot and generated TypeScript client are regenerated (60 paths, 80 schemas; `/api/v1` now has 57 paths and 71 operations).
- Audit log gains single `notification_channel.updated` events with safe diffs; enable/disable via toggle now records the same `{changes: {enabled: {from, to}}}` shape (no event if unchanged).
- The dedicated Edit dialog becomes the place to rotate webhook/Slack signing secrets, Teams action tokens and PagerDuty routing keys without deleting channels.
- Delete remains available for removing channels; editing never exposes stored secret material.

## Validation

- `tests/integration/test_incidents_notifications.py::test_notification_channel_update_rename_reconfigure_rotate_and_clear_secret` (CSRF, empty/identical no-op without audit, rename preserves secret, URL config update with SSRF/secret preservation, secret rotate/clear with signed delivery checks, enable/disable, exact audit metadata, no secret/URL leakage in audit responses, immutable type/unknown fields/invalid values 422, duplicate name 409, missing 404, PagerDuty key rotation and optional events_url clearing, email normalization/secret rejection, ANALYST 403, API-key read/write scope enforcement) and `tests/integration/test_sources_assets.py` (cross-tenant GET/PATCH 404).
- `apps/web/tests/channel-edit-dialog.test.tsx` (webhook edit with secret rotation, blank secret omission and clear checkbox, email recipient normalization, PagerDuty events_url clear, inline validation/API errors) and Playwright `notification channel lifecycle in settings` (edit channel name/URL/secret then delete).
- `tests/unit/test_sdk_client.py::test_notifications_api_channels_updates_secrets_and_deliveries` and `tests/unit/test_cli_flows.py::test_cli_notification_channels_and_secret_env` (SDK partial/clear payloads, CLI add/update/test/delete, env-only secrets, type-specific validation and exit codes).
