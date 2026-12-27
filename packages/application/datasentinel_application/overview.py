from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from datasentinel_domain.enums import HealthStatus, Permission

from datasentinel_application.access import require_permission
from datasentinel_application.models import Principal
from datasentinel_application.ports import Repository


class OverviewService:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def overview(self, principal: Principal, timeline_days: int = 14) -> dict[str, Any]:
        require_permission(principal, Permission.ASSETS_READ)
        org = principal.organization_id
        now = datetime.now(UTC)
        health = {h.value: 0 for h in HealthStatus}
        health.update(self.repo.count_assets_by_health(org))
        incidents = self.repo.count_incidents_by_state_and_severity(org)
        timeline = self.repo.check_outcomes_timeline(org, timeline_days)
        stale = self.repo.list_stale_assets(org, now - timedelta(hours=24), 8)
        runs = self.repo.list_runs(
            org,
            kind=None,
            status=None,
            asset_id=None,
            contract_version_id=None,
            limit=8,
            cursor=None,
        )
        return {
            "generated_at": now.isoformat(),
            "assets": {
                "total": sum(health.values()),
                "healthy": health.get(HealthStatus.HEALTHY.value, 0),
                "warning": health.get(HealthStatus.WARNING.value, 0),
                "critical": health.get(HealthStatus.CRITICAL.value, 0),
                "unknown": health.get(HealthStatus.UNKNOWN.value, 0),
            },
            "incidents": incidents,
            "check_timeline": timeline,
            "stale_assets": [
                {
                    "id": a.id,
                    "qualified_name": a.qualified_name,
                    "namespace": a.namespace,
                    "health_status": a.health_status,
                    "last_successful_check_at": a.last_successful_check_at.isoformat()
                    if a.last_successful_check_at
                    else None,
                    "last_discovered_at": a.last_discovered_at.isoformat()
                    if a.last_discovered_at
                    else None,
                }
                for a in stale
            ],
            "recent_runs": runs.items,
            "sources_count": self.repo.count_sources(org),
            "contracts_count": self.repo.count_contracts(org),
        }
