"""Ingestion of dbt test results as DataSentinel validation runs, checks and incidents."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any

from datasentinel_domain.enums import (
    CheckStatus,
    HealthStatus,
    IncidentEventType,
    IncidentState,
    RunKind,
    RunStatus,
    RunTrigger,
    Severity,
)
from datasentinel_domain.incidents import health_from_severities, incident_fingerprint
from datasentinel_integrations_dbt import DbtTestResult

from datasentinel_application.channels import iterate_enabled_channels
from datasentinel_application.models import (
    CheckResult,
    DataAsset,
    Incident,
    IncidentEvent,
    Principal,
    Run,
)
from datasentinel_application.ports import Repository

MAX_CHECK_KEY_LEN = 64


def dbt_check_key(unique_id: str) -> str:
    """Stable check key <= 64 chars (dbt unique_ids can be long)."""
    if len(unique_id) <= MAX_CHECK_KEY_LEN:
        return unique_id
    digest = hashlib.sha1(unique_id.encode("utf-8")).hexdigest()[:24]
    return f"dbt-{digest}"


def ingest_dbt_test_results(
    repo: Repository, principal: Principal, tests: list[DbtTestResult], now: datetime
) -> tuple[Run, dict[str, Any]]:
    """Persist dbt test outcomes as a completed validation run.

    - Every dbt test becomes a CheckResult with ``rule_type='dbt_test'``.
    - When a test's attached dataset matches an asset in the workspace, failing tests
      open/update incidents (deduplicated, with notification outbox rows) and passing
      tests auto-resolve them; asset health is recomputed.
    - Tests whose parent model is not catalogued are still stored on the run.
    """
    org = principal.organization_id
    asset_cache: dict[str, DataAsset | None] = {}
    resolved: list[tuple[DbtTestResult, DataAsset | None, str]] = []
    for test in tests:
        asset: DataAsset | None = None
        if test.attached_dataset:
            if test.attached_dataset not in asset_cache:
                asset_cache[test.attached_dataset] = repo.find_asset_by_qualified_name(
                    org, test.attached_dataset
                )
            asset = asset_cache[test.attached_dataset]
        resolved.append((test, asset, dbt_check_key(test.unique_id)))

    summary: dict[str, Any] = {
        "source": "dbt",
        "total": len(resolved),
        "passed": 0,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "severity_counts": {},
        "failed_checks": [],
    }
    for test, _asset, key in resolved:
        if test.status == CheckStatus.PASSED.value:
            summary["passed"] += 1
        elif test.status == CheckStatus.FAILED.value:
            summary["failed"] += 1
            summary["severity_counts"][test.severity] = (
                summary["severity_counts"].get(test.severity, 0) + 1
            )
            summary["failed_checks"].append(
                {
                    "check_id": key,
                    "name": test.name,
                    "rule_type": "dbt_test",
                    "severity": test.severity,
                    "status": CheckStatus.FAILED.value,
                    "message": test.message,
                }
            )
        elif test.status == CheckStatus.ERROR.value:
            summary["errors"] += 1
            summary["severity_counts"][test.severity] = (
                summary["severity_counts"].get(test.severity, 0) + 1
            )
            summary["failed_checks"].append(
                {
                    "check_id": key,
                    "name": test.name,
                    "rule_type": "dbt_test",
                    "severity": test.severity,
                    "status": CheckStatus.ERROR.value,
                    "message": test.message,
                }
            )
        else:
            summary["skipped"] += 1

    run_asset = next(
        (asset for test, asset, _ in resolved if asset is not None and test.status == "FAILED"),
        None,
    ) or next((asset for _test, asset, _ in resolved if asset is not None), None)

    run_id = str(uuid.uuid4())
    now_iso = now.isoformat()
    result_rows: list[CheckResult] = []
    for test, _asset, key in resolved:
        observed = {
            "unique_id": test.unique_id,
            "status": test.raw_status,
            "failures": test.failures,
            "attached_node": test.attached_node,
            "attached_dataset": test.attached_dataset,
            "attached_namespace": test.attached_namespace,
            "column": test.column,
            "execution_time_ms": test.execution_time_ms,
        }
        expected = {"status": "pass"}
        failures_note = f" ({test.failures} failing row(s))" if test.failures else ""
        message = (
            test.message
            or f"dbt test '{test.name}' reported status '{test.raw_status}'{failures_note}."
        )
        error_code = "dbt_test_error" if test.status == CheckStatus.ERROR.value else None
        result_rows.append(
            CheckResult(
                id=str(uuid.uuid4()),
                run_id=run_id,
                check_id=None,
                check_key=key,
                rule_type="dbt_test",
                name=test.name[:200],
                severity=test.severity,
                status=test.status,
                observed_json=observed,
                expected_json=expected,
                message=message[:2000],
                duration_ms=test.execution_time_ms,
                error_code=error_code,
                created_at=now,
            )
        )

    run = Run(
        id=run_id,
        organization_id=org,
        asset_id=run_asset.id if run_asset else None,
        contract_version_id=None,
        kind=RunKind.VALIDATION.value,
        trigger_type=RunTrigger.API.value,
        status=RunStatus.SUCCEEDED.value,
        idempotency_key=None,
        attempt_count=0,
        max_attempts=1,
        cancel_requested=False,
        queued_at=now,
        started_at=now,
        finished_at=now,
        heartbeat_at=now,
        error_code=None,
        error_message=None,
        summary_json=summary,
        params_json={
            "source": "dbt",
            "artifact": "run_results",
            "test_count": len(resolved),
            "ingested_at": now_iso,
        },
        created_by=principal.user_id,
        created_at=now,
    )
    repo.save_ingested_validation_run(run, result_rows)

    touched_assets: dict[str, DataAsset] = {}
    error_assets: set[str] = set()
    for test, asset, key in resolved:
        if asset is None:
            continue
        fingerprint = incident_fingerprint(asset.id, key)
        existing = repo.find_unresolved_incident(asset.id, fingerprint)
        failures_note = f" ({test.failures} failing row(s))" if test.failures else ""
        message = (
            test.message
            or f"dbt test '{test.name}' reported status '{test.raw_status}'{failures_note}."
        )
        observed = {
            "unique_id": test.unique_id,
            "status": test.raw_status,
            "failures": test.failures,
            "attached_dataset": test.attached_dataset,
            "column": test.column,
            "execution_time_ms": test.execution_time_ms,
        }
        expected = {"status": "pass"}
        if test.status == CheckStatus.FAILED.value:
            touched_assets[asset.id] = asset
            if existing is not None:
                repo.update_incident_recurrence(
                    existing.id, run_id, observed, expected, message[:2000], test.severity, now
                )
                repo.add_incident_event(
                    IncidentEvent(
                        id=str(uuid.uuid4()),
                        incident_id=existing.id,
                        event_type=IncidentEventType.RECURRED.value,
                        actor_id=None,
                        payload_safe_json={
                            "run_id": run_id,
                            "source": "dbt",
                            "test": test.unique_id,
                            "observed": observed,
                            "expected": expected,
                            "message": message[:2000],
                        },
                        created_at=now,
                    )
                )
            else:
                incident = Incident(
                    id=str(uuid.uuid4()),
                    organization_id=org,
                    asset_id=asset.id,
                    check_id=None,
                    check_key=key,
                    fingerprint=fingerprint,
                    title=f"dbt test {test.name} failed on {asset.qualified_name}"[:400],
                    severity=test.severity,
                    state=IncidentState.OPEN.value,
                    first_seen_at=now,
                    last_seen_at=now,
                    resolved_at=None,
                    acknowledged_at=None,
                    acknowledged_by=None,
                    resolution_note=None,
                    current_run_id=run_id,
                    observed_json=observed,
                    expected_json=expected,
                    explanation=message[:2000],
                    event_count=1,
                    created_at=now,
                    updated_at=now,
                )
                repo.create_incident(
                    incident,
                    IncidentEvent(
                        id=str(uuid.uuid4()),
                        incident_id=incident.id,
                        event_type=IncidentEventType.OPENED.value,
                        actor_id=None,
                        payload_safe_json={
                            "run_id": run_id,
                            "source": "dbt",
                            "test": test.unique_id,
                            "observed": observed,
                            "expected": expected,
                            "message": message[:2000],
                            "severity": test.severity,
                        },
                        created_at=now,
                    ),
                )
                for channel in iterate_enabled_channels(repo, org):
                    repo.ensure_delivery(incident.id, channel.id, "OPENED", now)
        elif test.status == CheckStatus.PASSED.value:
            touched_assets[asset.id] = asset
            if existing is not None:
                repo.update_incident_state(
                    existing.id,
                    IncidentState.RESOLVED.value,
                    now,
                    resolution_note=f"Auto-resolved: dbt test passed in ingestion {run_id}",
                    resolved_at=now,
                )
                repo.add_incident_event(
                    IncidentEvent(
                        id=str(uuid.uuid4()),
                        incident_id=existing.id,
                        event_type=IncidentEventType.AUTO_RESOLVED.value,
                        actor_id=None,
                        payload_safe_json={
                            "run_id": run_id,
                            "source": "dbt",
                            "test": test.unique_id,
                            "message": message[:2000],
                        },
                        created_at=now,
                    )
                )
        elif test.status == CheckStatus.ERROR.value:
            touched_assets[asset.id] = asset
            error_assets.add(asset.id)

    for asset_id, _asset in touched_assets.items():
        unresolved = repo.list_unresolved_incidents_for_asset(asset_id)
        if unresolved:
            health = health_from_severities([Severity(i.severity) for i in unresolved])
        elif asset_id in error_assets:
            health = HealthStatus.WARNING
        else:
            health = HealthStatus.HEALTHY
        repo.update_asset_health(asset_id, health.value, now, None, now)

    test_summary = {
        "total": summary["total"],
        "passed": summary["passed"],
        "failed": summary["failed"],
        "errors": summary["errors"],
        "skipped": summary["skipped"],
    }
    return run, test_summary
