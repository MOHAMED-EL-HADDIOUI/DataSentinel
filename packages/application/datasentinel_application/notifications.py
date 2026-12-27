from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import urllib.parse
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import structlog
from datasentinel_domain.enums import (
    DeliveryStatus,
    NotificationChannelType,
    Permission,
)
from datasentinel_domain.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RuleError,
)

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.channels import (
    iterate_enabled_channels_by_type,
)
from datasentinel_application.models import (
    NotificationChannel,
    NotificationDelivery,
    Page,
    Principal,
)
from datasentinel_application.outbound import (
    OutboundEmailError,
    OutboundEmailSender,
    OutboundHttp,
    OutboundRequestError,
)
from datasentinel_application.ports import Repository, SecretCipher
from datasentinel_application.security import SecretDecryptionError, validate_outbound_url
from datasentinel_application.settings import Settings
from datasentinel_application.trace_context import current_traceparent
from datasentinel_application.transactions import transactional_service

log = structlog.get_logger("datasentinel.notifications")
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
MAX_DELIVERY_ATTEMPTS = 3
PAGERDUTY_EVENTS_URL = "https://events.pagerduty.com/v2/enqueue"
_PAGERDUTY_SEVERITIES = {
    "INFO": "info",
    "WARNING": "warning",
    "ERROR": "error",
    "CRITICAL": "critical",
}


def _text(value: Any, limit: int) -> str:
    return ("" if value is None else str(value))[:limit]


def verify_slack_signature(
    signing_secret: str,
    timestamp: str,
    signature: str,
    body: bytes,
    *,
    now: float | None = None,
    tolerance_seconds: int = 300,
) -> bool:
    """Verify Slack's v0 request signature (HMAC-SHA256 over ts + raw body)."""
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    current = time.time() if now is None else now
    if abs(current - ts) > tolerance_seconds:
        return False
    signed = b"v0:" + timestamp.encode() + b":" + body
    expected = "v0=" + hmac.new(signing_secret.encode(), signed, hashlib.sha256).hexdigest()
    return bool(signature) and hmac.compare_digest(expected, signature)


def build_slack_payload(
    payload: dict[str, Any], *, include_actions: bool = False
) -> dict[str, Any]:
    """Build a Slack incoming-webhook message (Block Kit, aggregate metadata only)."""
    inc = payload["incident"]
    severity = _text(inc.get("severity"), 32)
    title = _text(inc.get("title"), 250)
    event_label = _text(payload.get("event"), 64).replace(".", " ").title()
    blocks: list[dict[str, Any]] = [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*[{severity}] {title}*"},
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Event:*\n{event_label}"},
                {"type": "mrkdwn", "text": f"*Asset:*\n{_text(inc.get('asset'), 200)}"},
                {"type": "mrkdwn", "text": f"*Check:*\n{_text(inc.get('check_key'), 64)}"},
                {"type": "mrkdwn", "text": f"*State:*\n{_text(inc.get('state'), 32)}"},
            ],
        },
    ]
    explanation = inc.get("explanation")
    if explanation:
        blocks.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": _text(explanation, 2900)},
            }
        )
    url = str(inc.get("url") or "")
    incident_id = str(inc.get("id") or "")
    elements: list[dict[str, Any]] = []
    if include_actions and incident_id:
        elements.extend(
            [
                {
                    "type": "button",
                    "action_id": "datasentinel_acknowledge",
                    "value": f"ack:{incident_id}",
                    "text": {"type": "plain_text", "text": "Acknowledge"},
                },
                {
                    "type": "button",
                    "action_id": "datasentinel_resolve",
                    "value": f"resolve:{incident_id}",
                    "style": "danger",
                    "text": {"type": "plain_text", "text": "Resolve"},
                },
            ]
        )
    if url:
        elements.append(
            {
                "type": "button",
                "action_id": "datasentinel_open",
                "style": "primary",
                "text": {"type": "plain_text", "text": "Open in DataSentinel"},
                "url": url,
            }
        )
    if elements:
        blocks.append({"type": "actions", "elements": elements})
    return {"text": f"[{severity}] {title}", "blocks": blocks}


def build_teams_payload(
    payload: dict[str, Any], *, include_actions: bool = False
) -> dict[str, Any]:
    """Build a Microsoft Teams incoming-webhook Adaptive Card message."""
    inc = payload["incident"]
    severity = _text(inc.get("severity"), 32)
    title = _text(inc.get("title"), 250)
    event_label = _text(payload.get("event"), 64).replace(".", " ").title()
    facts = [
        {"title": "Event", "value": event_label},
        {"title": "Severity", "value": severity},
        {"title": "State", "value": _text(inc.get("state"), 32)},
        {"title": "Asset", "value": _text(inc.get("asset"), 200)},
        {"title": "Check", "value": _text(inc.get("check_key"), 64)},
        {"title": "Occurrences", "value": _text(inc.get("occurrences"), 16)},
    ]
    body: list[dict[str, Any]] = [
        {
            "type": "TextBlock",
            "size": "Medium",
            "weight": "Bolder",
            "color": "Attention" if severity in {"CRITICAL", "ERROR"} else "Warning",
            "text": f"[{severity}] {title}",
            "wrap": True,
        },
        {"type": "FactSet", "facts": facts},
    ]
    explanation = inc.get("explanation")
    if explanation:
        body.append({"type": "TextBlock", "text": _text(explanation, 2000), "wrap": True})
    card: dict[str, Any] = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
    }
    url = str(inc.get("url") or "")
    incident_id = str(inc.get("id") or "")
    actions: list[dict[str, Any]] = []
    if include_actions and incident_id:
        actions.extend(
            [
                {
                    "type": "Action.Submit",
                    "title": "Acknowledge",
                    "data": {"datasentinel_action": "ack", "incident_id": incident_id},
                },
                {
                    "type": "Action.Submit",
                    "title": "Resolve",
                    "style": "destructive",
                    "data": {"datasentinel_action": "resolve", "incident_id": incident_id},
                },
            ]
        )
    if url:
        actions.append({"type": "Action.OpenUrl", "title": "Open in DataSentinel", "url": url})
    if actions:
        card["actions"] = actions
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": card,
            }
        ],
    }


def build_pagerduty_payload(payload: dict[str, Any], routing_key: str) -> dict[str, Any]:
    """Build a PagerDuty Events API v2 trigger payload (deduplicated by incident id)."""
    inc = payload["incident"]
    severity = _text(inc.get("severity"), 32)
    title = _text(inc.get("title"), 250)
    url = str(inc.get("url") or "")
    dedup_key = _text(inc.get("id"), 255)
    pagerduty_severity = _PAGERDUTY_SEVERITIES.get(severity, "error")
    body: dict[str, Any] = {
        "routing_key": routing_key,
        "event_action": "trigger",
        "payload": {
            "summary": f"[{severity}] {title}"[:1024],
            "source": f"datasentinel:{_text(inc.get('asset'), 240)}"[:255],
            "severity": pagerduty_severity,
            "timestamp": inc.get("first_seen_at"),
            "component": _text(inc.get("asset"), 255),
            "group": "DataSentinel",
            "class": _text(inc.get("check_key"), 255),
            "custom_details": {
                "incident_id": inc.get("id"),
                "state": inc.get("state"),
                "asset_id": inc.get("asset_id"),
                "check_key": inc.get("check_key"),
                "observed": inc.get("observed"),
                "expected": inc.get("expected"),
                "explanation": inc.get("explanation"),
                "occurrences": inc.get("occurrences"),
                "url": url,
            },
        },
    }
    if dedup_key:
        body["dedup_key"] = dedup_key
    if url:
        body["links"] = [{"href": url, "text": "Open in DataSentinel"}]
    return body


def _now() -> datetime:
    return datetime.now(UTC)


class DeliveryRetryableError(Exception):
    def __init__(self, message: str, retry_after_seconds: float) -> None:
        super().__init__(message)
        self.message = message
        self.retry_after_seconds = retry_after_seconds


@transactional_service
class NotificationService:
    def __init__(
        self,
        repo: Repository,
        cipher: SecretCipher,
        settings: Settings,
        *,
        outbound_http: OutboundHttp,
        email_sender: OutboundEmailSender,
    ) -> None:
        self.repo = repo
        self.cipher = cipher
        self.settings = settings
        self.outbound_http = outbound_http
        self.email_sender = email_sender

    # ---- channel management ----
    def list_channels(
        self, principal: Principal, limit: int = 50, cursor: str | None = None
    ) -> Page[NotificationChannel]:
        require_permission(principal, Permission.NOTIFICATIONS_READ)
        return self.repo.list_channels(principal.organization_id, limit, cursor)

    def list_deliveries(self, principal: Principal, limit: int = 50) -> list[NotificationDelivery]:
        require_permission(principal, Permission.NOTIFICATIONS_READ)
        return self.repo.list_deliveries(principal.organization_id, min(max(int(limit), 1), 200))

    def delivery_channel_type(self, delivery_id: str) -> str:
        context = self.repo.get_delivery_context(delivery_id)
        return context[2].type.lower() if context is not None else "unknown"

    def get_channel(self, principal: Principal, channel_id: str) -> NotificationChannel:
        require_permission(principal, Permission.NOTIFICATIONS_READ)
        channel = self.repo.get_channel(principal.organization_id, channel_id)
        if channel is None:
            raise NotFoundError("Notification channel not found")
        return channel

    def _validated_config(self, ctype: NotificationChannelType, cfg: Any) -> dict[str, Any]:
        if not isinstance(cfg, dict):
            raise RuleError("Channel config must be a JSON object")
        if ctype in {
            NotificationChannelType.WEBHOOK,
            NotificationChannelType.SLACK,
            NotificationChannelType.TEAMS,
        }:
            url = validate_outbound_url(
                str(cfg.get("url") or ""),
                allow_private_hosts=self.settings.allow_private_source_hosts,
            )
            return {"url": url}
        if ctype is NotificationChannelType.PAGERDUTY:
            if cfg.get("routing_key"):
                raise RuleError("PagerDuty routing_key must be provided in the secret field")
            safe_config: dict[str, Any] = {}
            events_url = cfg.get("events_url")
            if events_url:
                safe_config["events_url"] = validate_outbound_url(
                    str(events_url), allow_private_hosts=self.settings.allow_private_source_hosts
                )
            return safe_config
        recipients_raw = cfg.get("recipients")
        if isinstance(recipients_raw, str):
            recipients_raw = [r.strip() for r in recipients_raw.split(",") if r.strip()]
        if not isinstance(recipients_raw, list) or not recipients_raw:
            raise RuleError("Email channels require a non-empty 'recipients' list")
        if len(recipients_raw) > 20:
            raise RuleError("Email channels support at most 20 recipients")
        recipients: list[str] = []
        for recipient in recipients_raw:
            addr = str(recipient).strip().lower()
            if not _EMAIL_RE.match(addr) or len(addr) > 254:
                raise RuleError(f"Invalid recipient email address: {recipient!r}")
            recipients.append(addr)
        return {"recipients": recipients}

    def _encrypt_channel_secret(self, ctype: NotificationChannelType, secret: Any) -> str | None:
        if secret is not None and not isinstance(secret, dict):
            raise RuleError("Channel secret must be a JSON object")
        if ctype in {NotificationChannelType.WEBHOOK, NotificationChannelType.SLACK}:
            if secret and set(secret) - {"signing_secret"}:
                raise RuleError(f"{ctype.value} secret only accepts 'signing_secret'")
            signing_secret = (secret or {}).get("signing_secret")
            if signing_secret:
                if not isinstance(signing_secret, str) or len(signing_secret) > 512:
                    raise RuleError("signing_secret must be a string of at most 512 characters")
                return self.cipher.encrypt(json.dumps({"signing_secret": signing_secret}))
            return None
        if ctype is NotificationChannelType.TEAMS:
            if secret and set(secret) - {"action_token"}:
                raise RuleError("TEAMS secret only accepts 'action_token'")
            action_token = (secret or {}).get("action_token")
            if action_token:
                if not isinstance(action_token, str) or len(action_token) > 512:
                    raise RuleError("action_token must be a string of at most 512 characters")
                return self.cipher.encrypt(json.dumps({"action_token": action_token}))
            return None
        if ctype is NotificationChannelType.PAGERDUTY:
            if secret and set(secret) - {"routing_key"}:
                raise RuleError("PagerDuty secret only accepts 'routing_key'")
            routing_key = (secret or {}).get("routing_key")
            if (
                not isinstance(routing_key, str)
                or not routing_key.strip()
                or len(routing_key) > 512
            ):
                raise RuleError(
                    "PagerDuty channels require a non-empty 'routing_key' in secret "
                    "(max 512 characters)"
                )
            return self.cipher.encrypt(json.dumps({"routing_key": routing_key.strip()}))
        if secret:
            raise RuleError("EMAIL channels do not accept secrets")
        return None

    def create_channel(
        self,
        principal: Principal,
        *,
        name: str,
        channel_type: str,
        config: dict[str, Any] | None = None,
        secret: dict[str, Any] | None = None,
    ) -> NotificationChannel:
        require_permission(principal, Permission.NOTIFICATIONS_WRITE)
        name = (name or "").strip()
        if not name or len(name) > 120:
            raise RuleError("Channel name is required and must be at most 120 characters")
        try:
            ctype = NotificationChannelType(str(channel_type).upper())
        except ValueError as exc:
            raise RuleError(
                "Channel type must be WEBHOOK, EMAIL, SLACK, TEAMS or PAGERDUTY"
            ) from exc
        cfg = config or {}
        safe_config = self._validated_config(ctype, cfg)
        encrypted = self._encrypt_channel_secret(ctype, secret)
        now = _now()
        channel = self.repo.create_channel(
            principal.organization_id, name, ctype.value, safe_config, encrypted, True, now
        )
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "notification_channel.created",
            "notification_channel",
            channel.id,
            {"name": name, "type": ctype.value},
            now=now,
        )
        self.repo.commit()
        return channel

    def update_channel(
        self, principal: Principal, channel_id: str, updates: dict[str, Any]
    ) -> NotificationChannel:
        require_permission(principal, Permission.NOTIFICATIONS_WRITE)
        updates = dict(updates)
        expected_version = updates.pop("expected_version", None)
        if expected_version is not None and (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise RuleError("expected_version must be a positive integer")
        existing = self.repo.get_channel(principal.organization_id, channel_id)
        if existing is None:
            raise NotFoundError("Notification channel not found")
        if expected_version is not None and expected_version != existing.version:
            raise ConflictError(
                "Notification channel was modified by someone else; refresh and retry"
            )
        ctype = NotificationChannelType(existing.type)
        name = existing.name
        enabled = existing.enabled
        config = dict(existing.config_safe_json)
        encrypted = existing.secret_encrypted
        changes: dict[str, Any] = {}

        if "name" in updates:
            raw_name = updates["name"]
            if not isinstance(raw_name, str):
                raise RuleError("Channel name is required and must be at most 120 characters")
            name = raw_name.strip()
            if not name or len(name) > 120:
                raise RuleError("Channel name is required and must be at most 120 characters")
            if name != existing.name:
                changes["name"] = {"from": existing.name, "to": name}
        if "enabled" in updates:
            raw_enabled = updates["enabled"]
            if not isinstance(raw_enabled, bool):
                raise RuleError("enabled must be a boolean")
            enabled = raw_enabled
            if enabled != existing.enabled:
                changes["enabled"] = {"from": existing.enabled, "to": enabled}
        if "config" in updates:
            raw_config = updates["config"]
            if not isinstance(raw_config, dict):
                raise RuleError("Channel config must be a JSON object")
            new_config = self._validated_config(ctype, raw_config)
            if new_config != existing.config_safe_json:
                config = new_config
                old_config = existing.config_safe_json
                changed_keys = sorted(
                    key
                    for key in set(old_config) | set(new_config)
                    if old_config.get(key) != new_config.get(key)
                )
                changes["config"] = {"changed_keys": changed_keys}
        if "secret" in updates:
            raw_secret = updates["secret"]
            if raw_secret is not None and not isinstance(raw_secret, dict):
                raise RuleError("Channel secret must be a JSON object")
            new_encrypted = self._encrypt_channel_secret(ctype, raw_secret)
            if new_encrypted != existing.secret_encrypted:
                encrypted = new_encrypted
                changes["secret"] = "cleared" if new_encrypted is None else "rotated"

        if not changes:
            return existing
        now = _now()
        updated = self.repo.update_channel(
            principal.organization_id,
            channel_id,
            expected_version=existing.version,
            name=name,
            config_safe_json=config,
            secret_encrypted=encrypted,
            enabled=enabled,
            now=now,
        )
        if updated is None:
            raise NotFoundError("Notification channel not found")
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "notification_channel.updated",
            "notification_channel",
            channel_id,
            {"changes": changes},
            now=now,
        )
        self.repo.commit()
        return updated

    def delete_channel(self, principal: Principal, channel_id: str) -> None:
        require_permission(principal, Permission.NOTIFICATIONS_WRITE)
        existing = self.repo.get_channel(principal.organization_id, channel_id)
        if existing is None:
            raise NotFoundError("Notification channel not found")
        if not self.repo.delete_channel(principal.organization_id, channel_id):
            raise NotFoundError("Notification channel not found")
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "notification_channel.deleted",
            "notification_channel",
            channel_id,
            {"name": existing.name},
            now=_now(),
        )
        self.repo.commit()

    def retry_delivery(self, principal: Principal, delivery_id: str) -> Any:
        require_permission(principal, Permission.NOTIFICATIONS_WRITE)
        existing = self.repo.get_delivery_for_organization(principal.organization_id, delivery_id)
        if existing is None:
            raise NotFoundError("Notification delivery not found")
        if existing.status != DeliveryStatus.FAILED.value:
            raise ConflictError("Only failed notification deliveries can be retried")
        now = _now()
        reset = self.repo.reset_failed_delivery_for_retry(principal.organization_id, delivery_id)
        if reset is None:
            raise ConflictError("Notification delivery is no longer failed; refresh and retry")
        self.repo.add_outbox_event(
            principal.organization_id,
            "notification.deliver",
            delivery_id,
            {"delivery_id": delivery_id},
            now,
        )
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "notification_delivery.retried",
            "notification_delivery",
            delivery_id,
            {
                "channel_id": existing.channel_id,
                "incident_id": existing.incident_id,
                "event_type": existing.event_type,
            },
            now=now,
        )
        self.repo.commit()
        refreshed = self.repo.get_delivery_for_organization(principal.organization_id, delivery_id)
        return refreshed if refreshed is not None else reset

    def test_webhook(
        self, principal: Principal, url: str, signing_secret: str | None = None
    ) -> dict[str, Any]:
        require_permission(principal, Permission.NOTIFICATIONS_WRITE)
        validate_outbound_url(url, allow_private_hosts=self.settings.allow_private_source_hosts)
        payload = {
            "event": "webhook.test",
            "message": "This is a DataSentinel webhook test notification.",
            "sent_at": _now().isoformat(),
        }
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "DataSentinel/0.1",
            "X-DataSentinel-Event": "webhook.test",
        }
        traceparent = current_traceparent()
        if traceparent:
            headers["traceparent"] = traceparent
        if signing_secret:
            digest = hmac.new(signing_secret.encode(), body, hashlib.sha256).hexdigest()
            headers["X-DataSentinel-Signature"] = f"sha256={digest}"
        try:
            status_code = self.outbound_http.post_json(
                url,
                body=body,
                headers=headers,
                timeout=self.settings.notification_timeout_seconds,
                allow_private_hosts=self.settings.allow_private_source_hosts,
            )
            ok = 200 <= status_code < 300
            return {
                "ok": ok,
                "status_code": status_code,
                "message": "Webhook delivered" if ok else f"Webhook responded HTTP {status_code}",
            }
        except OutboundRequestError as exc:
            return {
                "ok": False,
                "status_code": None,
                "message": f"Webhook request failed: {exc.reason}",
            }

    def _sample_payload(self) -> dict[str, Any]:
        now = _now().isoformat()
        return {
            "event": "channel.test",
            "incident": {
                "id": "00000000-0000-4000-8000-000000000000",
                "title": "Test notification from DataSentinel",
                "state": "OPEN",
                "severity": "WARNING",
                "check_key": "channel-test",
                "asset": "sample.asset",
                "asset_id": "00000000-0000-4000-8000-000000000001",
                "observed": {"test": True},
                "expected": {"event": "channel.test"},
                "explanation": (
                    "This is a DataSentinel notification channel test (aggregate metadata only)."
                ),
                "first_seen_at": now,
                "last_seen_at": now,
                "occurrences": 1,
                "url": f"{self.settings.public_base_url.rstrip('/')}/settings?tab=notifications",
            },
            "sent_at": now,
        }

    def test_channel(self, principal: Principal, channel_id: str) -> dict[str, Any]:
        require_permission(principal, Permission.NOTIFICATIONS_WRITE)
        channel = self.repo.get_channel(principal.organization_id, channel_id)
        if channel is None:
            raise NotFoundError("Notification channel not found")
        if channel.type == NotificationChannelType.WEBHOOK.value:
            url = str(channel.config_safe_json.get("url") or "")
            signing_secret: str | None = None
            if channel.secret_encrypted:
                try:
                    secret_data = json.loads(self.cipher.decrypt(channel.secret_encrypted))
                    signing_secret = secret_data.get("signing_secret")
                except (SecretDecryptionError, ValueError, json.JSONDecodeError):
                    return {
                        "ok": False,
                        "status_code": None,
                        "message": "Channel secret could not be decrypted",
                    }
            return self.test_webhook(principal, url, signing_secret)
        payload = self._sample_payload()
        inc = payload["incident"]
        sample_incident = SimpleNamespace(
            id=inc["id"],
            title=inc["title"],
            severity=inc["severity"],
            state=inc["state"],
            check_key=inc["check_key"],
            explanation=inc["explanation"],
        )
        sample_asset = SimpleNamespace(qualified_name=inc["asset"], id=inc["asset_id"])
        try:
            if channel.type == NotificationChannelType.EMAIL.value:
                _retryable, error = self._send_email(
                    channel, sample_asset, sample_incident, payload
                )
            elif channel.type == NotificationChannelType.SLACK.value:
                _retryable, error = self._send_slack(channel, payload)
            elif channel.type == NotificationChannelType.TEAMS.value:
                _retryable, error = self._send_teams(channel, payload)
            elif channel.type == NotificationChannelType.PAGERDUTY.value:
                _retryable, error = self._send_pagerduty(channel, payload)
            else:
                return {
                    "ok": False,
                    "status_code": None,
                    "message": f"Unsupported notification channel type '{channel.type}'",
                }
        except SecretDecryptionError:
            return {
                "ok": False,
                "status_code": None,
                "message": "Channel secret could not be decrypted",
            }
        except Exception as exc:
            return {
                "ok": False,
                "status_code": None,
                "message": f"Test delivery failed: {exc.__class__.__name__}",
            }
        if error is None:
            return {"ok": True, "status_code": None, "message": "Test notification delivered"}
        return {"ok": False, "status_code": None, "message": error}

    # ---- delivery (worker) ----
    def _payload(
        self, incident_id: str, event_type: str, incident: Any, asset: Any
    ) -> dict[str, Any]:
        return {
            "event": f"incident.{event_type.lower()}",
            "incident": {
                "id": incident.id,
                "title": incident.title,
                "state": incident.state,
                "severity": incident.severity,
                "check_key": incident.check_key,
                "asset": asset.qualified_name,
                "asset_id": asset.id,
                "observed": incident.observed_json,
                "expected": incident.expected_json,
                "explanation": incident.explanation,
                "first_seen_at": incident.first_seen_at.isoformat(),
                "last_seen_at": incident.last_seen_at.isoformat(),
                "occurrences": incident.event_count,
                "url": f"{self.settings.public_base_url.rstrip('/')}/incidents/{incident.id}",
            },
            "sent_at": _now().isoformat(),
        }

    def deliver(self, delivery_id: str) -> str:
        """Attempt one delivery. Raises DeliveryRetryableError for transient failures."""
        context = self.repo.get_delivery_context(delivery_id)
        if context is None:
            return "not_found"
        delivery, incident, channel, asset = context
        if delivery.status != DeliveryStatus.PENDING.value:
            return f"skipped_{delivery.status.lower()}"
        now = _now()
        if channel.circuit_open_until is not None and channel.circuit_open_until > now:
            error = "Notification circuit breaker is open; delivery suppressed"
            self.repo.mark_delivery_result(
                delivery_id,
                DeliveryStatus.FAILED.value,
                delivery.attempt_count,
                error,
                None,
                now,
            )
            self.repo.commit()
            log.warning(
                "notification_circuit_open",
                delivery_id=delivery_id,
                channel_id=channel.id,
                channel_type=channel.type.lower(),
                retry_at=channel.circuit_open_until.isoformat(),
            )
            return "circuit_open"
        payload = self._payload(incident.id, delivery.event_type, incident, asset)
        attempt = delivery.attempt_count + 1
        error: str | None = None
        retryable = False
        try:
            if channel.type == NotificationChannelType.WEBHOOK.value:
                retryable, error = self._send_webhook(
                    channel, delivery.event_type, payload, delivery.id
                )
            elif channel.type == NotificationChannelType.EMAIL.value:
                retryable, error = self._send_email(channel, asset, incident, payload)
            elif channel.type == NotificationChannelType.SLACK.value:
                retryable, error = self._send_slack(channel, payload)
            elif channel.type == NotificationChannelType.TEAMS.value:
                retryable, error = self._send_teams(channel, payload)
            elif channel.type == NotificationChannelType.PAGERDUTY.value:
                retryable, error = self._send_pagerduty(channel, payload)
            else:
                retryable, error = False, f"Unsupported notification channel type '{channel.type}'"
        except SecretDecryptionError:
            retryable, error = False, "Channel secret could not be decrypted"
        except Exception as exc:
            retryable, error = True, f"Notification delivery failed: {exc.__class__.__name__}"

        if error is None:
            self.repo.mark_delivery_result(
                delivery_id, DeliveryStatus.SENT.value, attempt, None, now, now
            )
            self.repo.record_channel_delivery_success(channel.id)
            self.repo.commit()
            if (
                channel.consecutive_failures >= self.settings.notification_circuit_breaker_threshold
                or channel.circuit_open_until is not None
            ):
                log.info(
                    "notification_circuit_closed",
                    channel_id=channel.id,
                    channel_type=channel.type.lower(),
                )
            return "sent"
        if retryable:
            opened = self.repo.record_channel_delivery_failure(
                channel.id,
                now,
                threshold=self.settings.notification_circuit_breaker_threshold,
                cooldown_seconds=self.settings.notification_circuit_breaker_cooldown_seconds,
            )
            if opened:
                log.warning(
                    "notification_circuit_opened",
                    channel_id=channel.id,
                    channel_type=channel.type.lower(),
                    threshold=self.settings.notification_circuit_breaker_threshold,
                    cooldown_seconds=self.settings.notification_circuit_breaker_cooldown_seconds,
                )
        if retryable and attempt < MAX_DELIVERY_ATTEMPTS:
            self.repo.mark_delivery_result(
                delivery_id, DeliveryStatus.PENDING.value, attempt, error[:300], None, now
            )
            self.repo.commit()
            raise DeliveryRetryableError(
                error[:300],
                retry_after_seconds=min(5.0 * (2 ** (attempt - 1)), 60.0)
                + (uuid.uuid4().int % 1000) / 1000.0,
            )
        self.repo.mark_delivery_result(
            delivery_id, DeliveryStatus.FAILED.value, attempt, error[:300], None, now
        )
        self.repo.commit()
        log.warning("notification_failed", delivery_id=delivery_id, error=error[:300])
        return "failed"

    def _send_webhook(
        self,
        channel: NotificationChannel,
        event_type: str,
        payload: dict[str, Any],
        delivery_id: str,
    ) -> tuple[bool, str | None]:
        url = str(channel.config_safe_json.get("url") or "")
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "DataSentinel/0.1",
            "X-DataSentinel-Event": f"incident.{event_type.lower()}",
            "X-DataSentinel-Delivery": delivery_id,
        }
        traceparent = current_traceparent()
        if traceparent:
            headers["traceparent"] = traceparent
        if channel.secret_encrypted:
            secret_data = json.loads(self.cipher.decrypt(channel.secret_encrypted))
            secret = str(secret_data.get("signing_secret") or "")
            if secret:
                digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
                headers["X-DataSentinel-Signature"] = f"sha256={digest}"
        try:
            code = self.outbound_http.post_json(
                url,
                body=body,
                headers=headers,
                timeout=self.settings.notification_timeout_seconds,
                allow_private_hosts=self.settings.allow_private_source_hosts,
            )
        except OutboundRequestError as exc:
            return True, f"Webhook request failed: {exc.reason}"
        if 200 <= code < 300:
            return False, None
        # 4xx (except 408/429) are permanent; 5xx and throttling are retryable.
        if 400 <= code < 500 and code not in (408, 429):
            return False, f"Webhook rejected the notification with HTTP {code}"
        return True, f"Webhook responded HTTP {code}"

    def _post_json(
        self, url: str, body: dict[str, Any], label: str
    ) -> tuple[bool, str | None, int | None]:
        raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "DataSentinel/0.1",
        }
        traceparent = current_traceparent()
        if traceparent:
            headers["traceparent"] = traceparent
        try:
            code = self.outbound_http.post_json(
                url,
                body=raw,
                headers=headers,
                timeout=self.settings.notification_timeout_seconds,
                allow_private_hosts=self.settings.allow_private_source_hosts,
            )
        except OutboundRequestError as exc:
            return True, f"{label} request failed: {exc.reason}", None
        if 200 <= code < 300:
            return False, None, code
        if 400 <= code < 500 and code not in (408, 429):
            return False, f"{label} rejected the notification with HTTP {code}", code
        return True, f"{label} responded HTTP {code}", code

    def handle_slack_interaction(self, body: bytes, timestamp: str, signature: str) -> str:
        """Verify a Slack block_actions callback and ack/resolve the incident.

        Signature verification tries each enabled Slack channel's signing
        secret; a match proves the request came from that Slack app. The
        incident action runs as a synthetic ANALYST principal scoped to the
        matched channel's organization, with the Slack user id recorded as
        the actor (and in the resolution/acknowledge note).
        """
        matched: NotificationChannel | None = None
        for channel in iterate_enabled_channels_by_type(
            self.repo, NotificationChannelType.SLACK.value
        ):
            if not channel.secret_encrypted:
                continue
            try:
                secret_data = json.loads(self.cipher.decrypt(channel.secret_encrypted))
            except Exception:
                continue
            signing_secret = str(secret_data.get("signing_secret") or "")
            if signing_secret and verify_slack_signature(
                signing_secret, timestamp, signature, body
            ):
                matched = channel
                break
        if matched is None:
            raise PermissionDeniedError("Invalid Slack signature")
        try:
            form = urllib.parse.parse_qs(body.decode("utf-8"))
            payload = json.loads(form["payload"][0])
        except (KeyError, IndexError, ValueError, UnicodeDecodeError) as exc:
            raise RuleError("Invalid Slack interaction payload") from exc
        actions = payload.get("actions") if isinstance(payload, dict) else None
        if not isinstance(actions, list) or not actions or not isinstance(actions[0], dict):
            raise RuleError("Invalid Slack interaction payload")
        value = str(actions[0].get("value") or "")
        verb, _, incident_id = value.partition(":")
        if verb not in {"ack", "resolve"} or not incident_id:
            raise RuleError("Unsupported Slack interaction action")
        slack_user = str((payload.get("user") or {}).get("id") or "unknown")[:32]
        actor_id = f"slack:{slack_user}"[:36]
        from datasentinel_application.incidents import IncidentService

        service = IncidentService(self.repo)
        principal = Principal(
            organization_id=matched.organization_id,
            organization_slug="",
            user_id=actor_id,
            email="slack-interaction",
            display_name=f"Slack {slack_user}",
            role="ANALYST",
            auth_type="session",
        )
        try:
            if verb == "ack":
                service.acknowledge(
                    principal,
                    incident_id,
                    note=f"Acknowledged via Slack by {slack_user}",
                )
                return f"Incident acknowledged via Slack by {slack_user}."
            service.resolve(
                principal,
                incident_id,
                note=f"Resolved via Slack by {slack_user}",
            )
            return f"Incident resolved via Slack by {slack_user}."
        except ConflictError:
            state_word = "acknowledged" if verb == "ack" else "resolved"
            return f"Incident was already {state_word} or resolved."

    def _send_slack(
        self, channel: NotificationChannel, payload: dict[str, Any]
    ) -> tuple[bool, str | None]:
        url = str(channel.config_safe_json.get("url") or "")
        if not url:
            return False, "Slack channel has no webhook URL"
        retryable, error, _code = self._post_json(
            url,
            build_slack_payload(payload, include_actions=bool(channel.secret_encrypted)),
            "Slack",
        )
        return retryable, error

    def handle_teams_action(self, authorization: str, body: dict[str, Any]) -> str:
        """Handle a Power Automate-bridged Teams card action.

        The flow that receives the Adaptive Card submit calls this endpoint
        with ``Authorization: Bearer <action_token>`` (the channel secret).
        The token is verified in constant time against every enabled TEAMS
        channel; the action then runs as a synthetic ANALYST principal in
        that channel's organization with the Teams user recorded as actor.
        """
        presented = ""
        if authorization and authorization.lower().startswith("bearer "):
            presented = authorization[7:].strip()
        matched: NotificationChannel | None = None
        if presented:
            for channel in iterate_enabled_channels_by_type(
                self.repo, NotificationChannelType.TEAMS.value
            ):
                if not channel.secret_encrypted:
                    continue
                try:
                    secret_data = json.loads(self.cipher.decrypt(channel.secret_encrypted))
                except Exception:
                    continue
                expected = str(secret_data.get("action_token") or "")
                if expected and hmac.compare_digest(expected, presented):
                    matched = channel
                    break
        if matched is None:
            raise PermissionDeniedError("Invalid Teams action token")
        incident_id = str(body.get("incident_id") or "")
        action = str(body.get("action") or body.get("datasentinel_action") or "")
        if not incident_id or action not in {"ack", "resolve"}:
            raise RuleError("Teams action requires incident_id and action ack|resolve")
        teams_user = str(body.get("user_name") or body.get("user") or "unknown")[:64]
        actor_id = f"teams:{teams_user}"[:36]
        from datasentinel_application.incidents import IncidentService

        service = IncidentService(self.repo)
        principal = Principal(
            organization_id=matched.organization_id,
            organization_slug="",
            user_id=actor_id,
            email="teams-action",
            display_name=f"Teams {teams_user}",
            role="ANALYST",
            auth_type="session",
        )
        try:
            if action == "ack":
                service.acknowledge(
                    principal,
                    incident_id,
                    note=f"Acknowledged via Microsoft Teams by {teams_user}",
                )
                return f"Incident acknowledged via Microsoft Teams by {teams_user}."
            service.resolve(
                principal,
                incident_id,
                note=f"Resolved via Microsoft Teams by {teams_user}",
            )
            return f"Incident resolved via Microsoft Teams by {teams_user}."
        except ConflictError:
            state_word = "acknowledged" if action == "ack" else "resolved"
            return f"Incident was already {state_word} or resolved."

    def _send_teams(
        self, channel: NotificationChannel, payload: dict[str, Any]
    ) -> tuple[bool, str | None]:
        url = str(channel.config_safe_json.get("url") or "")
        if not url:
            return False, "Microsoft Teams channel has no webhook URL"
        retryable, error, _code = self._post_json(
            url,
            build_teams_payload(payload, include_actions=bool(channel.secret_encrypted)),
            "Microsoft Teams",
        )
        return retryable, error

    def _send_pagerduty(
        self, channel: NotificationChannel, payload: dict[str, Any]
    ) -> tuple[bool, str | None]:
        if not channel.secret_encrypted:
            return False, "PagerDuty channel has no routing key"
        secret_data = json.loads(self.cipher.decrypt(channel.secret_encrypted))
        routing_key = str(secret_data.get("routing_key") or "")
        if not routing_key:
            return False, "PagerDuty channel has no routing key"
        url = str(channel.config_safe_json.get("events_url") or PAGERDUTY_EVENTS_URL)
        retryable, error, _code = self._post_json(
            url, build_pagerduty_payload(payload, routing_key), "PagerDuty"
        )
        return retryable, error

    def _send_email(
        self, channel: NotificationChannel, asset: Any, incident: Any, payload: dict[str, Any]
    ) -> tuple[bool, str | None]:
        if not self.settings.smtp_host:
            return False, "SMTP is not configured on the server"
        recipients = list(channel.config_safe_json.get("recipients") or [])
        if not recipients:
            return False, "Email channel has no recipients"
        subject = f"[DataSentinel][{incident.severity}] {incident.title}"
        body = "\n".join(
            [
                f"Incident: {incident.title}",
                f"Severity: {incident.severity}",
                f"State: {incident.state}",
                f"Asset: {asset.qualified_name}",
                f"Check: {incident.check_key}",
                "",
                incident.explanation or "",
                "",
                f"Open in DataSentinel: {payload['incident']['url']}",
                "",
                "This message contains aggregate check metadata only.",
            ]
        )
        try:
            self.email_sender.send(
                host=self.settings.smtp_host,
                port=self.settings.smtp_port,
                starttls=self.settings.smtp_starttls,
                username=self.settings.smtp_username,
                password=self.settings.smtp_password,
                from_addr=self.settings.smtp_from,
                recipients=recipients,
                subject=subject,
                body=body,
            )
        except OutboundEmailError as exc:
            return True, f"SMTP delivery failed: {exc.reason}"
        return False, None
