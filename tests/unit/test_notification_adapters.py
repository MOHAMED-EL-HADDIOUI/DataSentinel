from __future__ import annotations

from typing import Any

from datasentinel_application.notifications import (
    PAGERDUTY_EVENTS_URL,
    build_pagerduty_payload,
    build_slack_payload,
    build_teams_payload,
)


def _payload(
    *, severity: str = "CRITICAL", title: str = "Check failed", explanation: str | None = "Why"
) -> dict[str, Any]:
    return {
        "event": "incident.opened",
        "incident": {
            "id": "incident-123",
            "title": title,
            "state": "OPEN",
            "severity": severity,
            "check_key": "orders-id-not-null",
            "asset": "orders.csv",
            "asset_id": "asset-1",
            "observed": {"null_count": 2},
            "expected": {"null_count": 0},
            "explanation": explanation,
            "first_seen_at": "2026-12-21T10:00:00+00:00",
            "last_seen_at": "2026-12-21T10:00:00+00:00",
            "occurrences": 1,
            "url": "https://datasentinel.example/incidents/incident-123",
        },
        "sent_at": "2026-12-21T10:00:00+00:00",
    }


def test_slack_payload_block_kit_and_truncation() -> None:
    body = build_slack_payload(_payload(title="T" * 400, explanation="E" * 5000))
    assert body["text"].startswith("[CRITICAL] ")
    assert len(body["text"]) < 300
    blocks = body["blocks"]
    assert blocks[0]["type"] == "section"
    fields = blocks[1]["fields"]
    assert any("orders.csv" in f["text"] for f in fields)
    assert any("orders-id-not-null" in f["text"] for f in fields)
    assert blocks[2]["text"]["text"] == "E" * 2900
    action = blocks[3]["elements"][0]
    assert action["url"] == "https://datasentinel.example/incidents/incident-123"
    assert action["text"]["text"] == "Open in DataSentinel"
    assert "raw_rows" not in str(body)


def test_teams_payload_adaptive_card() -> None:
    body = build_teams_payload(_payload(severity="WARNING", explanation=None))
    assert body["type"] == "message"
    attachment = body["attachments"][0]
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    card = attachment["content"]
    assert card["type"] == "AdaptiveCard" and card["version"] == "1.4"
    heading = card["body"][0]
    assert heading["color"] == "Warning"
    assert "[WARNING] Check failed" in heading["text"]
    facts = {f["title"]: f["value"] for f in card["body"][1]["facts"]}
    assert facts["Asset"] == "orders.csv"
    assert facts["Check"] == "orders-id-not-null"
    assert facts["Event"] == "Incident Opened"
    assert card["actions"][0]["url"].endswith("/incidents/incident-123")
    # No explanation block when explanation is absent.
    assert len(card["body"]) == 2


def test_pagerduty_payload_mapping_and_limits() -> None:
    body = build_pagerduty_payload(_payload(severity="CRITICAL", title="T" * 2000), "routing-key")
    assert body["routing_key"] == "routing-key"
    assert body["event_action"] == "trigger"
    assert body["dedup_key"] == "incident-123"
    event = body["payload"]
    assert event["severity"] == "critical"
    assert event["source"].startswith("datasentinel:orders.csv")
    assert len(event["summary"]) <= 1024
    assert event["component"] == "orders.csv"
    assert event["class"] == "orders-id-not-null"
    assert event["custom_details"]["observed"] == {"null_count": 2}
    assert event["custom_details"]["expected"] == {"null_count": 0}
    assert event["custom_details"]["url"].endswith("/incidents/incident-123")
    assert body["links"][0]["href"].endswith("/incidents/incident-123")
    assert PAGERDUTY_EVENTS_URL == "https://events.pagerduty.com/v2/enqueue"
    severity_map = {
        sev: build_pagerduty_payload(_payload(severity=sev), "k")["payload"]["severity"]
        for sev in ("INFO", "WARNING", "ERROR", "CRITICAL")
    }
    assert severity_map == {
        "INFO": "info",
        "WARNING": "warning",
        "ERROR": "error",
        "CRITICAL": "critical",
    }


def test_slack_payload_interactive_actions_only_when_requested() -> None:
    plain = build_slack_payload(_payload())
    plain_actions = [b for b in plain["blocks"] if b["type"] == "actions"]
    assert plain_actions and len(plain_actions[0]["elements"]) == 1  # Open URL only

    interactive = build_slack_payload(_payload(), include_actions=True)
    elements = next(b for b in interactive["blocks"] if b["type"] == "actions")["elements"]
    by_id = {e["action_id"]: e for e in elements}
    assert by_id["datasentinel_acknowledge"]["value"] == "ack:incident-123"
    assert by_id["datasentinel_resolve"]["value"] == "resolve:incident-123"
    assert by_id["datasentinel_resolve"]["style"] == "danger"
    assert by_id["datasentinel_open"]["url"].endswith("/incidents/incident-123")


def test_verify_slack_signature() -> None:
    import hashlib
    import hmac
    import time

    from datasentinel_application.notifications import verify_slack_signature

    body = b"payload=%7B%7D"
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(b"secret", f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    assert verify_slack_signature("secret", ts, sig, body) is True
    assert verify_slack_signature("wrong", ts, sig, body) is False
    assert verify_slack_signature("secret", ts, sig, b"tampered") is False
    assert verify_slack_signature("secret", str(int(time.time()) - 10_000), sig, body) is False
    assert verify_slack_signature("secret", "not-a-ts", sig, body) is False


def test_teams_payload_submit_actions_only_when_requested() -> None:
    plain = build_teams_payload(_payload())
    plain_card = plain["attachments"][0]["content"]
    assert [a["type"] for a in plain_card["actions"]] == ["Action.OpenUrl"]

    interactive = build_teams_payload(_payload(), include_actions=True)
    card = interactive["attachments"][0]["content"]
    submits = {a["title"]: a for a in card["actions"] if a["type"] == "Action.Submit"}
    assert submits["Acknowledge"]["data"] == {
        "datasentinel_action": "ack",
        "incident_id": "incident-123",
    }
    assert submits["Resolve"]["data"] == {
        "datasentinel_action": "resolve",
        "incident_id": "incident-123",
    }
