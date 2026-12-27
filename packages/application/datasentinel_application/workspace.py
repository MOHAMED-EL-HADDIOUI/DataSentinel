"""Workspace retention policy and safe workspace export (application service)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from typing import Any

from datasentinel_domain.enums import Permission
from datasentinel_domain.errors import NotFoundError, RuleError

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.models import Organization, Principal
from datasentinel_application.ports import Repository
from datasentinel_application.transactions import transactional_service

RETENTION_KEYS: tuple[str, ...] = (
    "completed_runs_days",
    "published_outbox_days",
    "asset_profiles_days",
    "metric_observations_days",
    "resolved_incidents_days",
    "audit_events_days",
)

# Retention setting key -> purge cutoffs key used by the repository.
_RETENTION_TO_PURGE: dict[str, str] = {
    "completed_runs_days": "completed_runs",
    "published_outbox_days": "outbox_events",
    "asset_profiles_days": "asset_profiles",
    "metric_observations_days": "metric_observations",
    "resolved_incidents_days": "resolved_incidents",
    "audit_events_days": "audit_events",
}

MAX_RETENTION_DAYS = 3650
MIN_AUDIT_RETENTION_DAYS = 30

_BANNED_EXPORT_KEYS = {
    "secret_encrypted",
    "key_hash",
    "password_hash",
    "token_hash",
    "signing_secret",
    "routing_key",
}


def _validate_value(key: str, value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuleError(f"Retention value for '{key}' must be a whole number of days or null")
    if value < 1 or value > MAX_RETENTION_DAYS:
        raise RuleError(
            f"Retention value for '{key}' must be between 1 and {MAX_RETENTION_DAYS} days"
        )
    if key == "audit_events_days" and value < MIN_AUDIT_RETENTION_DAYS:
        raise RuleError(
            f"Audit retention must be at least {MIN_AUDIT_RETENTION_DAYS} days "
            "(or null to keep audit events indefinitely)"
        )
    return value


def normalize_retention(raw: Any, *, strict: bool = True) -> dict[str, int | None]:
    """Return a full retention mapping (missing/invalid values become ``None`` when lenient)."""
    source = raw if isinstance(raw, dict) else {}
    result: dict[str, int | None] = {}
    for key in RETENTION_KEYS:
        value = source.get(key)
        if strict:
            result[key] = _validate_value(key, value)
        else:
            try:
                result[key] = _validate_value(key, value)
            except RuleError:
                result[key] = None
    return result


def retention_cutoffs(
    retention: dict[str, int | None], now: datetime
) -> dict[str, datetime | None]:
    """Map retention day counts to absolute purge cutoffs (``None`` = keep forever)."""
    normalized = normalize_retention(retention, strict=False)
    cutoffs: dict[str, datetime | None] = {}
    for setting_key, purge_key in _RETENTION_TO_PURGE.items():
        days = normalized.get(setting_key)
        cutoffs[purge_key] = (now - timedelta(days=days)) if days is not None else None
    return cutoffs


def _safe_dump(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _safe_dump(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(k): _safe_dump(v) for k, v in value.items() if k not in _BANNED_EXPORT_KEYS}
    if isinstance(value, (list, tuple, set)):
        return [_safe_dump(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _now() -> datetime:
    return datetime.now(UTC)


def _workspace_out(org: Organization) -> dict[str, Any]:
    settings = org.settings_json if isinstance(org.settings_json, dict) else {}
    return {
        "id": org.id,
        "name": org.name,
        "slug": org.slug,
        "created_at": org.created_at,
        "retention": normalize_retention(settings.get("retention"), strict=False),
    }


@transactional_service
class WorkspaceService:
    """Workspace settings (retention), safe export and retention purging."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    # ---- workspace / retention ----
    def get_workspace(self, principal: Principal) -> dict[str, Any]:
        require_permission(principal, Permission.ORGANIZATION_READ)
        org = self.repo.get_organization(principal.organization_id)
        if org is None:
            raise NotFoundError("Organization not found")
        return _workspace_out(org)

    def rename_workspace(self, principal: Principal, name: str) -> dict[str, Any]:
        require_permission(principal, Permission.ORGANIZATION_WRITE)
        name = name.strip()
        if not name or len(name) > 120:
            raise RuleError("Organization name is required and must be at most 120 characters")
        org = self.repo.get_organization(principal.organization_id)
        if org is None:
            raise NotFoundError("Organization not found")
        if org.name == name:
            return _workspace_out(org)
        updated = self.repo.update_organization_name(org.id, name)
        if updated is None:
            raise NotFoundError("Organization not found")
        audit(
            self.repo,
            org.id,
            principal.user_id,
            "workspace.renamed",
            "organization",
            org.id,
            {"from": org.name, "to": name},
            now=_now(),
        )
        self.repo.commit()
        return _workspace_out(updated)

    def update_retention(self, principal: Principal, updates: dict[str, Any]) -> dict[str, Any]:
        require_permission(principal, Permission.ORGANIZATION_WRITE)
        unknown = sorted(set(updates) - set(RETENTION_KEYS))
        if unknown:
            raise RuleError(f"Unknown retention keys: {', '.join(unknown)}")
        for key, value in updates.items():
            _validate_value(key, value)
        org = self.repo.get_organization(principal.organization_id)
        if org is None:
            raise NotFoundError("Organization not found")
        settings = dict(org.settings_json) if isinstance(org.settings_json, dict) else {}
        merged = normalize_retention(settings.get("retention"), strict=False)
        merged.update(updates)
        merged = normalize_retention(merged, strict=True)
        settings["retention"] = merged
        updated = self.repo.update_organization_settings(org.id, settings)
        if updated is None:
            raise NotFoundError("Organization not found")
        now = _now()
        audit(
            self.repo,
            org.id,
            principal.user_id,
            "workspace.retention_updated",
            "organization",
            org.id,
            {"retention": merged},
            now=now,
        )
        self.repo.commit()
        return _workspace_out(updated)

    # ---- export ----
    def export_workspace(self, principal: Principal, limit: int = 500) -> dict[str, Any]:
        require_permission(principal, Permission.AUDIT_READ)
        org = self.repo.get_organization(principal.organization_id)
        if org is None:
            raise NotFoundError("Organization not found")
        limit = max(1, min(int(limit), 5000))
        org_id = org.id
        members = [
            {
                "user_id": user.id,
                "email": user.email,
                "display_name": user.display_name,
                "role": membership.role,
                "created_at": membership.created_at.isoformat(),
            }
            for membership, user in self.repo.list_members(org_id, limit)
        ]
        sources = [
            {**_safe_dump(s), "has_secret": bool(s.secret_encrypted)}
            for s in self.repo.list_data_sources(org_id, limit, None).items
        ]
        assets = _safe_dump(
            self.repo.list_assets(
                org_id,
                q=None,
                health=None,
                source_id=None,
                asset_type=None,
                sort="name",
                limit=limit,
                cursor=None,
            ).items
        )
        contracts = _safe_dump(
            self.repo.list_contracts(
                org_id, asset_id=None, status=None, limit=limit, cursor=None
            ).items
        )
        runs = _safe_dump(
            self.repo.list_runs(
                org_id,
                kind=None,
                status=None,
                asset_id=None,
                contract_version_id=None,
                limit=limit,
                cursor=None,
            ).items
        )
        incidents = _safe_dump(
            self.repo.list_incidents(
                org_id,
                state=None,
                severity=None,
                asset_id=None,
                q=None,
                limit=limit,
                cursor=None,
            ).items
        )
        channels = [
            {**_safe_dump(c), "has_secret": bool(c.secret_encrypted)}
            for c in self.repo.list_channels(org_id, limit, None).items
        ]
        invitations = _safe_dump(self.repo.list_invitations(org_id, limit))
        audit_events = _safe_dump(self.repo.list_audit_events(org_id, limit, None).items)
        settings = org.settings_json if isinstance(org.settings_json, dict) else {}
        truncated = any(
            len(items) >= limit
            for items in (
                members,
                runs,
                incidents,
                audit_events,
                assets,
                contracts,
                invitations,
                sources,
                channels,
            )
        )
        return {
            "format": "datasentinel-workspace-export",
            "version": 1,
            "exported_at": _now().isoformat(),
            "organization": {
                "id": org.id,
                "name": org.name,
                "slug": org.slug,
                "created_at": org.created_at.isoformat(),
            },
            "retention": normalize_retention(settings.get("retention"), strict=False),
            "members": members,
            "invitations": invitations,
            "data_sources": sources,
            "assets": assets,
            "contracts": contracts,
            "runs": runs,
            "incidents": incidents,
            "notification_channels": channels,
            "audit_events": audit_events,
            "counts": {
                "members": len(members),
                "invitations": len(invitations),
                "data_sources": len(sources),
                "assets": len(assets),
                "contracts": len(contracts),
                "runs": len(runs),
                "incidents": len(incidents),
                "notification_channels": len(channels),
                "audit_events": len(audit_events),
            },
            "truncated": truncated,
        }

    # ---- retention purge (worker) ----
    def purge_organization(
        self, organization_id: str, *, now: datetime | None = None
    ) -> dict[str, int]:
        org = self.repo.get_organization(organization_id)
        if org is None:
            return {}
        settings = org.settings_json if isinstance(org.settings_json, dict) else {}
        retention = normalize_retention(settings.get("retention"), strict=False)
        current = now or _now()
        cutoffs = retention_cutoffs(retention, current)
        # Stale sessions and terminal invitations are always cleaned up (fixed
        # 30-day window), even when no retention policy is configured.
        cutoffs["stale_sessions"] = current - timedelta(days=30)
        cutoffs["stale_invitations"] = current - timedelta(days=30)
        counts = self.repo.purge_organization_data(organization_id, cutoffs)
        if any(counts.values()):
            audit(
                self.repo,
                organization_id,
                None,
                "workspace.retention_purged",
                "organization",
                organization_id,
                {"deleted": counts, "retention": retention},
                now=current,
            )
        self.repo.commit()
        return counts

    def purge_all(self, *, now: datetime | None = None) -> dict[str, dict[str, int]]:
        results: dict[str, dict[str, int]] = {}
        cursor: str | None = None
        while True:
            page = self.repo.list_organizations(200, cursor)
            for org in page.items:
                counts = self.purge_organization(org.id, now=now)
                if counts:
                    results[org.id] = counts
            if not page.next_cursor:
                break
            cursor = page.next_cursor
        return results
