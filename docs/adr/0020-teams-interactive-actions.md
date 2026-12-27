# ADR-0020: Microsoft Teams interactive actions via Power Automate bridge token

- Status: Accepted
- Date: 2026-12-21
- Owners: Backend/API Engineer, Security Engineer

## Context

Teams Adaptive Card `Action.Submit` buttons post back to the workflow webhook that delivered the card; they cannot carry per-request credentials. Any design that embeds a shared secret in card data leaks it to every channel member. Slack-style request signing does not exist for Teams incoming webhooks.

## Decision

- TEAMS channels may carry an optional encrypted `action_token` secret. When present, `build_teams_payload(..., include_actions=True)` adds **Acknowledge**/**Resolve** `Action.Submit` buttons whose `data` contains only `{datasentinel_action, incident_id}` (no credential).
- The documented flow is: Teams Workflows webhook → Power Automate flow → HTTP action `POST /api/v1/integrations/teams/actions` with header `Authorization: Bearer <action_token>` and JSON `{incident_id, action: "ack"|"resolve", user_name}`.
- `NotificationService.handle_teams_action` verifies the presented token in constant time against every enabled TEAMS channel's decrypted `action_token`; on match it runs `IncidentService.acknowledge/resolve` as a synthetic ANALYST principal in that channel's organization (actor `teams:<user_name>`, notes `Acknowledged/Resolved via Microsoft Teams by <user>`), mapping state conflicts to a friendly 200 text. Bad tokens → `401 invalid_teams_token`; malformed bodies → `422`.
- The endpoint is rate-limited (60/min/IP) and requires no session. Unknown TEAMS secret keys are rejected at channel creation; the token is never rendered into cards, API responses, audit events or delivery errors.

## Alternatives considered

- Embedding the token in card `data`: rejected — visible to channel members and forgeable by any viewer.
- Legacy Teams outgoing-webhook HMAC: rejected — that protocol targets bot-app messaging extensions, not incoming-webhook Workflows cards.
- Deep links with GET actions: rejected — same CSRF/link-scanner problems as Slack (ADR-0017).

## Consequences

- Teams interactive actions require one Power Automate HTTP step between the workflow trigger and DataSentinel; setup is documented in the runbook and the channel form hint.
- No migration: action tokens reuse `secret_encrypted`.

## Validation

`tests/unit/test_notification_adapters.py` (submit actions only when requested; no token in payload) and `tests/integration/test_incidents_notifications.py::test_teams_interactive_actions_via_bridge_token` (creation validation, card buttons, bad token 401, ack/resolve transitions with Teams actor/notes, bad verb 422, token never disclosed).
