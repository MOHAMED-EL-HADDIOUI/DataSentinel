from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from datasentinel_application.models import (
    DataSource,
    NotificationChannel,
    Principal,
)
from datasentinel_application.workspace import (
    RETENTION_KEYS,
    WorkspaceService,
    normalize_retention,
    retention_cutoffs,
)
from datasentinel_domain.errors import RuleError

pytestmark = pytest.mark.unit


def test_normalize_retention_defaults_and_lenient_mode() -> None:
    assert normalize_retention(None) == {key: None for key in RETENTION_KEYS}
    assert normalize_retention({}) == {key: None for key in RETENTION_KEYS}
    merged = normalize_retention({"completed_runs_days": 30, "audit_events_days": 90})
    assert merged["completed_runs_days"] == 30
    assert merged["audit_events_days"] == 90
    assert merged["asset_profiles_days"] is None
    # Lenient mode coerces stored garbage to None instead of raising.
    lenient = normalize_retention(
        {"completed_runs_days": "soon", "audit_events_days": 5}, strict=False
    )
    assert lenient["completed_runs_days"] is None
    assert lenient["audit_events_days"] is None


@pytest.mark.parametrize(
    "key,value",
    [
        ("completed_runs_days", 0),
        ("completed_runs_days", -1),
        ("completed_runs_days", 3651),
        ("completed_runs_days", True),
        ("completed_runs_days", 1.5),
        ("audit_events_days", 29),
    ],
)
def test_normalize_retention_rejects_invalid_values(key: str, value: object) -> None:
    with pytest.raises(RuleError):
        normalize_retention({key: value})


def test_retention_cutoffs_maps_days_to_purge_cutoffs() -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    cutoffs = retention_cutoffs(
        {"completed_runs_days": 30, "audit_events_days": 90, "asset_profiles_days": None},
        now,
    )
    assert cutoffs["completed_runs"] == now - timedelta(days=30)
    assert cutoffs["audit_events"] == now - timedelta(days=90)
    assert cutoffs["asset_profiles"] is None
    assert cutoffs["metric_observations"] is None
    assert cutoffs["outbox_events"] is None
    assert cutoffs["resolved_incidents"] is None


def _export_principal() -> Principal:
    return Principal(
        organization_id="org-1",
        organization_slug="test-org",
        user_id="user-1",
        email="owner@example.com",
        display_name="Owner",
        role="OWNER",
        auth_type="session",
    )


@dataclass
class _Collection:
    items: list[Any]


class _ExportRepo:
    def __init__(self, *, sources: list[Any] | None = None, channels: list[Any] | None = None):
        self._sources = sources or []
        self._channels = channels or []
        self._org = SimpleNamespace(
            id="org-1",
            name="Org",
            slug="test-org",
            created_at=datetime(2026, 12, 21, tzinfo=UTC),
            settings_json={},
        )

    def get_organization(self, organization_id: str) -> Any:
        return self._org if organization_id == "org-1" else None

    def list_members(self, organization_id: str, limit: int = 200) -> list[Any]:
        return []

    def list_data_sources(self, *args: Any, **kwargs: Any) -> _Collection:
        return _Collection(self._sources)

    def list_assets(self, *args: Any, **kwargs: Any) -> _Collection:
        return _Collection([])

    def list_contracts(self, *args: Any, **kwargs: Any) -> _Collection:
        return _Collection([])

    def list_runs(self, *args: Any, **kwargs: Any) -> _Collection:
        return _Collection([])

    def list_incidents(self, *args: Any, **kwargs: Any) -> _Collection:
        return _Collection([])

    def list_channels(self, *args: Any, **kwargs: Any) -> _Collection:
        return _Collection(self._channels)

    def list_invitations(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []

    def list_audit_events(self, *args: Any, **kwargs: Any) -> _Collection:
        return _Collection([])


def _export_source() -> DataSource:
    now = datetime(2026, 12, 21, tzinfo=UTC)
    return DataSource(
        id="source-1",
        organization_id="org-1",
        name="files",
        type="csv",
        config_safe_json={"path": "examples/sample-data"},
        status="OK",
        last_tested_at=now,
        version=1,
        created_by=None,
        created_at=now,
        updated_at=now,
    )


def _export_channel() -> NotificationChannel:
    now = datetime(2026, 12, 21, tzinfo=UTC)
    return NotificationChannel(
        id="channel-1",
        organization_id="org-1",
        name="hook",
        type="WEBHOOK",
        config_safe_json={"url": "https://example.com/hook"},
        enabled=True,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize(
    "sources,channels,expected",
    [
        ([], [], False),
        ([_export_source()], [], True),
        ([], [_export_channel()], True),
    ],
)
def test_workspace_export_marks_truncated_for_sources_and_channels(
    sources: list[Any], channels: list[Any], expected: bool
) -> None:
    service = WorkspaceService(cast(Any, _ExportRepo(sources=sources, channels=channels)))
    exported = service.export_workspace(_export_principal(), limit=1)
    assert exported["truncated"] is expected
