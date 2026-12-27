# ADR-0010: Provider adapters for Slack, Microsoft Teams and PagerDuty notifications

- Status: Accepted
- Date: 2026-12-21
- Owners: Backend/API Engineer, Security Engineer

## Context

v0.1.0 shipped webhook (HMAC-signed) and SMTP email notification channels backed by a durable outbox with retries and per-`(incident, channel, event)` deduplication. Teams also need first-class Slack, Microsoft Teams and PagerDuty destinations without weakening the existing privacy, SSRF and secret-handling rules. Each provider has a different payload schema and authentication model.

## Decision

- Extend `NotificationChannelType` with `SLACK`, `TEAMS` and `PAGERDUTY` (no database migration: `notification_channels.type` is a string column and payload details live in `config_safe_json` / `secret_encrypted`).
- **Configuration & secrets** (`NotificationService.create_channel`):
  - Slack and Microsoft Teams are incoming webhook URLs stored in `config_safe_json.url` after `validate_outbound_url` (SSRF policy identical to generic webhooks: metadata endpoints always blocked; private/loopback require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`). They accept no secret; supplying one is rejected.
  - PagerDuty takes `secret.routing_key` (Events API v2 integration key), encrypted with Fernet and never returned by the API, audit log, deliveries or errors. `config.routing_key` is rejected to prevent accidental plaintext storage. Optional `config.events_url` overrides the fixed default `https://events.pagerduty.com/v2/enqueue` (for EU regions or proxies) and is validated with the same SSRF policy at creation and delivery time.
- **Payloads** are pure builders exported from `datasentinel_application.notifications` (`build_slack_payload`, `build_teams_payload`, `build_pagerduty_payload`) so they are unit-testable without network calls:
  - Slack: Block Kit message with severity/title header, asset/check/state fields, truncated explanation (≤2900 chars), and an "Open in DataSentinel" button.
  - Microsoft Teams: `message` envelope with an Adaptive Card 1.4 containing severity-coloured heading, FactSet and OpenUrl action.
  - PagerDuty: Events API v2 `trigger` event with `dedup_key = incident.id` (PagerDuty-side deduplication), severity mapping (`INFO→info`, `WARNING→warning`, `ERROR→error`, `CRITICAL→critical`), summary ≤1024 chars, `source = datasentinel:<asset>`, links and `custom_details` containing aggregate observed/expected evidence, incident URL and counts only.
  - All payloads contain aggregate check metadata only; no raw rows, samples or secrets (except PagerDuty's routing key in the request body to the Events API).
- **Delivery**: a shared `_post_json` helper validates the destination URL again at delivery time, sends JSON with `User-Agent: DataSentinel/0.1`, disables redirects and classifies responses: 2xx success; 4xx except 408/429 permanent failure; 408/429/5xx/network errors retryable with the existing exponential backoff (max 3 attempts). Failed deliveries never log request bodies or secrets.
- **Testing**: new authenticated endpoint `POST /api/v1/notification-channels/{channel_id}/test` (rate-limited 20/min per org, `notifications:write`) builds a sample payload and dispatches using the **stored** channel configuration/secrets, so the UI can test Slack/Teams/PagerDuty/email/webhook without re-entering secrets. The legacy `POST /api/v1/webhooks/test` remains for stateless webhook URL tests.
- **UI**: Settings → Notifications supports all five channel types, masks routing keys/secrets, shows PagerDuty's optional Events API URL (never the key), uses the stored-config test endpoint, and updates icons/badges.

## Alternatives considered

- Provider SDKs (slack_sdk, pagerduty client, botframework): rejected — add heavy dependencies for simple JSON webhooks; our own HTTP helper keeps retry/SSRF/dedupe behaviour uniform.
- Storing PagerDuty routing key in `config_safe_json`: rejected — config is returned by the API/UI and audit metadata; secrets must stay encrypted.
- New database migration: rejected for these providers — `type` is already a free string; schema-specific config is JSONB.

## Consequences

- Notifications now cover webhook, SMTP, Slack, Microsoft Teams and PagerDuty; member invitations shipped separately in ADR-0015.
- PagerDuty Events API v2 failures are visible in delivery history with safe HTTP status messages; PagerDuty-side deduplication uses the DataSentinel incident id.
- Slack/Teams webhook URLs and optional PagerDuty proxy URL follow the same SSRF rules as generic webhooks (validated twice). The default PagerDuty SaaS endpoint is HTTPS and validated the same way on delivery.

## Validation

`tests/unit/test_notification_adapters.py` (payload structure, truncation, severity mapping, limits) and `tests/integration/test_incidents_notifications.py::test_slack_teams_pagerduty_channels_and_test_endpoint` (creation validation, secret non-disclosure, stored-config test endpoint, incident fan-out, permanent 4xx classification). Existing webhook/email/retry/dedupe tests continue to run unchanged.
