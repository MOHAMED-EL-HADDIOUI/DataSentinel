# ADR-0017: Slack interactive Acknowledge/Resolve actions with request-signature verification

- Status: Accepted
- Date: 2026-12-21
- Owners: Backend/API Engineer, Security Engineer

## Context

Slack incident notifications previously linked out to the dashboard. Acknowledging and resolving incidents from Slack reduces triage latency, but Slack callbacks are unauthenticated HTTP requests by default — they must be verified cryptographically before mutating incident state.

## Decision

- Slack channels may now carry an optional encrypted `signing_secret` (the Slack app signing secret). When present, `build_slack_payload(..., include_actions=True)` adds **Acknowledge** and **Resolve** Block Kit buttons (values `ack:<incident_id>` / `resolve:<incident_id>`) alongside the Open button. Channels without a secret render the Open button only. Unknown secret keys are rejected at creation.
- New endpoint `POST /api/v1/integrations/slack/interactions` (no session/API-key auth, rate-limited 60/min/IP):
  - Reads the raw body and verifies Slack's `v0` signature (`X-Slack-Signature` = `v0=HMAC_SHA256(signing_secret, "v0:<timestamp>:<body>")`, ±300 s tolerance, constant-time compare) against each enabled Slack channel's decrypted signing secret (`list_enabled_channels_by_type`); no match → `401 invalid_slack_signature`.
  - Parses the form-encoded `payload` Block Kit action, extracts verb + incident id, and runs `IncidentService.acknowledge/resolve` as a synthetic ANALYST principal scoped to the matched channel's organization with actor id `slack:<slack_user_id>` and notes `Acknowledged/Resolved via Slack by <user>`. Already-transitioned incidents return a friendly 200 text instead of an error.
  - Responds Slack-style JSON (`response_type: in_channel`, `replace_original: true`, confirmation text).
- Slack app setup (documented in Settings UI hint and runbook): create an app, enable Interactivity, set the Request URL to `https://<api-host>/api/v1/integrations/slack/interactions`, copy the Signing Secret into the channel, and reinstall the app. Incident messages then gain functional buttons.

## Alternatives considered

- Signed deep links (`/incidents/{id}?action=ack` GET): rejected — GET mutations are link-scannable and CSRF-prone.
- Per-channel callback tokens in button values: rejected — Slack's signing secret is the platform-standard mechanism and binds requests to the app.
- Microsoft Teams interactive actions in the same wave: initially deferred — Teams uses outgoing-webhook tokens with a different payload contract (Adaptive Card `Action.Submit` via Workflows). Implemented separately in [ADR-0020](0020-teams-interactive-actions.md) with a Power Automate-bridged bearer action token.

## Consequences

- Signature verification tries each enabled Slack channel secret (small N, constant-time per candidate); disabled channels' buttons stop working.
- Audit/event actor ids for Slack actions are `slack:<user_id>` and do not correspond to DataSentinel user accounts; notes carry the Slack user id for traceability.
- No migration: signing secrets reuse `secret_encrypted`.

## Validation

`tests/unit/test_notification_adapters.py` (button rendering with/without actions, signature accept/reject/expiry) and `tests/integration/test_incidents_notifications.py::test_slack_interactive_acknowledge_and_resolve` (buttons only on secret-backed channel, secret never in payload/APIs, bad signature 401, ack→resolve transitions with Slack actor/notes, idempotent re-ack).
