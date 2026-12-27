"""Worker-side run execution: discovery, profiling and contract validation.

All final validation writes (check results, metric observations, incidents, delivery
outbox rows, asset health and run completion) happen in a single database
transaction so a crash never leaves an incident without its notification outbox
entry or a run stuck between states.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from datasentinel_anomaly import Observation
from datasentinel_connectors_base.errors import ConnectorError, ConnectorTimeoutError
from datasentinel_connectors_base.models import (
    AssetRef,
    CheckOutcome,
    ExecutionOptions,
    ProfileOptions,
)
from datasentinel_connectors_base.rule_sql import ANOMALY_METRIC_RULES, DRIFT_RULES
from datasentinel_contracts import parse_contract_spec
from datasentinel_domain.enums import (
    TERMINAL_RUN_STATUSES,
    CheckStatus,
    HealthStatus,
    IncidentEventType,
    IncidentState,
    RunKind,
    RunStatus,
    Severity,
)
from datasentinel_domain.incidents import health_from_severities, incident_fingerprint
from datasentinel_engine import PlannedCheck, compile_contract, summarize_outcomes
from datasentinel_engine.anomaly import evaluate_anomaly_check
from datasentinel_engine.drift import evaluate_distribution_drift

from datasentinel_application.channels import iterate_enabled_channels
from datasentinel_application.models import (
    AssetProfileRecord,
    BaselineModel,
    CheckResult,
    DataSource,
    Incident,
    IncidentEvent,
    MetricObservation,
    Run,
    SchemaSnapshotRecord,
)
from datasentinel_application.ports import ConnectorProvider, Repository
from datasentinel_application.security import SecretDecryptionError
from datasentinel_application.settings import Settings
from datasentinel_application.transactions import transactional_service

log = structlog.get_logger("datasentinel.executor")


def _now() -> datetime:
    return datetime.now(UTC)


class RetryLater(Exception):
    """Raised to tell a worker adapter to retry the task after a backoff."""

    def __init__(self, delay_seconds: float, code: str, message: str) -> None:
        super().__init__(message)
        self.delay_seconds = delay_seconds
        self.code = code
        self.message = message


def _asset_ref(asset: Any) -> AssetRef:
    return AssetRef(
        qualified_name=asset.qualified_name,
        namespace=asset.namespace,
        asset_type=asset.asset_type,
        owner=asset.owner,
        tags=list(asset.tags or []),
    )


@transactional_service
class RunExecutor:
    def __init__(self, repo: Repository, provider: ConnectorProvider, settings: Settings) -> None:
        self.repo = repo
        self.provider = provider
        self.settings = settings

    # ---- public entry point ----
    def execute(self, run_id: str) -> str:
        run = self.repo.get_run_for_worker(run_id)
        if run is None:
            return "not_found"
        status = RunStatus(run.status)
        if status in TERMINAL_RUN_STATUSES:
            return status.value
        if status == RunStatus.RUNNING:
            # Another delivery already claimed this run; tasks are idempotent.
            return "already_running"
        if not self.repo.claim_run(run_id, _now()):
            self.repo.rollback()
            refreshed = self.repo.get_run_for_worker(run_id)
            return refreshed.status if refreshed else "not_found"
        self.repo.commit()
        run = self.repo.get_run_for_worker(run_id)
        if run is None:
            return "not_found"
        try:
            if run.kind == RunKind.DISCOVERY.value:
                self._run_discovery(run)
            elif run.kind == RunKind.PROFILE.value:
                self._run_profile(run)
            elif run.kind == RunKind.VALIDATION.value:
                self._run_validation(run)
            else:
                self._finish(
                    run,
                    RunStatus.FAILED,
                    error_code="unsupported_kind",
                    error_message="Unsupported run kind",
                )
        except RetryLater:
            raise
        except ConnectorError as exc:
            self._handle_connector_failure(run, exc)
        except SecretDecryptionError:
            self.repo.rollback()
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="secret_error",
                error_message="Stored credentials could not be decrypted",
            )
        except Exception:
            self.repo.rollback()
            log.exception("run_execution_failed", run_id=run_id)
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="internal_error",
                error_message="Unexpected execution error",
            )
        refreshed = self.repo.get_run_for_worker(run_id)
        return refreshed.status if refreshed else "unknown"

    # ---- worker lifecycle/query helpers (keep repository inside application layer) ----
    def get_run_snapshot(self, run_id: str) -> Run | None:
        return self.repo.get_run_for_worker(run_id)

    def list_check_results(self, run_id: str) -> list[CheckResult]:
        return self.repo.list_check_results(run_id)

    def fail_retry_exhausted(self, run_id: str) -> None:
        fresh = self.repo.get_run_for_worker(run_id)
        if fresh is None:
            return
        self.repo.finish_run(
            fresh.id,
            RunStatus.FAILED.value,
            {"error": "retry_exhausted"},
            _now(),
            error_code="retry_exhausted",
            error_message="Task retries were exhausted",
        )
        self.repo.commit()

    # ---- helpers ----
    def _finish(
        self,
        run: Run,
        status: RunStatus,
        *,
        summary: dict[str, Any] | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        self.repo.finish_run(run.id, status.value, summary or {}, _now(), error_code, error_message)
        self.repo.commit()

    def _handle_connector_failure(self, run: Run, exc: ConnectorError) -> None:
        self.repo.rollback()
        now = _now()
        attempts_used = run.attempt_count + 1
        if exc.retryable and attempts_used < run.max_attempts:
            self.repo.requeue_run(run.id, exc.code, exc.message, now)
            self.repo.commit()
            # Exponential backoff with small jitter; capped at 60s.
            delay = min(5.0 * (2**run.attempt_count), 60.0) + (uuid.uuid4().int % 1000) / 1000.0
            raise RetryLater(delay, exc.code, exc.message) from exc
        status = RunStatus.TIMED_OUT if isinstance(exc, ConnectorTimeoutError) else RunStatus.FAILED
        self._finish(run, status, error_code=exc.code, error_message=exc.message)

    def _cancel_requested(self, run: Run) -> bool:
        fresh = self.repo.get_run_for_worker(run.id)
        if fresh is None or not fresh.cancel_requested:
            return False
        self.repo.finish_run(run.id, RunStatus.CANCELLED.value, {"cancel_requested": True}, _now())
        self.repo.commit()
        return True

    def _heartbeat(self, run: Run) -> None:
        self.repo.heartbeat_run(run.id, _now())
        self.repo.commit()

    def _load_source(self, source_id: str | None, organization_id: str) -> DataSource:
        if not source_id:
            raise ConnectorError("Source reference is missing", code="invalid_run")
        source = self.repo.get_data_source_for_worker(source_id)
        if source is None or source.organization_id != organization_id:
            raise ConnectorError("Source no longer exists", code="source_not_found")
        return source

    # ---- discovery ----
    def _run_discovery(self, run: Run) -> None:
        source = self._load_source(run.params_json.get("source_id"), run.organization_id)
        if self._cancel_requested(run):
            return
        connector = self.provider.open(source)
        try:
            discovered = connector.discover_assets()
        finally:
            connector.close()
        if self._cancel_requested(run):
            return
        now = _now()
        summary = self.repo.upsert_assets(
            run.organization_id, source.id, f"{source.type}://{source.name}", discovered, now
        )
        self.repo.set_data_source_status(source.id, "OK", now)
        self.repo.finish_run(
            run.id,
            RunStatus.SUCCEEDED.value,
            {
                "discovered": summary.discovered,
                "created": summary.created,
                "updated": summary.updated,
                "schema_changes": summary.schema_changes,
            },
            now,
        )
        self.repo.commit()

    # ---- profile ----
    def _incremental_watermark(self, asset_id: str, column: str) -> str | None:
        """Latest watermark recorded by a previous INCREMENTAL profile on this column."""
        for profile in self.repo.list_profiles(asset_id, 20):
            raw = profile.profile_json if isinstance(profile.profile_json, dict) else {}
            nested = raw.get("table")
            table = nested if isinstance(nested, dict) else raw
            if not isinstance(table, dict):
                continue
            if table.get("strategy") != "INCREMENTAL":
                continue
            if table.get("incremental_column") != column:
                continue
            watermark = table.get("incremental_watermark")
            return str(watermark) if watermark is not None else None
        return None

    def _run_profile(self, run: Run) -> None:
        if not run.asset_id:
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="invalid_run",
                error_message="Profile run has no asset",
            )
            return
        asset = self.repo.get_asset_for_worker(run.asset_id)
        if asset is None or asset.organization_id != run.organization_id:
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="asset_not_found",
                error_message="Asset no longer exists",
            )
            return
        source = self._load_source(asset.data_source_id, run.organization_id)
        try:
            options = ProfileOptions.model_validate(run.params_json.get("options") or {})
        except Exception:
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="invalid_run",
                error_message="Invalid profile options",
            )
            return
        if options.strategy == "INCREMENTAL" and options.incremental_column:
            options.incremental_since = self._incremental_watermark(
                asset.id, options.incremental_column
            )
        if self._cancel_requested(run):
            return
        connector = self.provider.open(source)
        try:
            result = connector.profile(_asset_ref(asset), options)
        finally:
            connector.close()
        if self._cancel_requested(run):
            return
        now = _now()
        table = result.table
        schema_json = result.schema_snapshot.model_dump(mode="json")
        self.repo.save_asset_profile(
            AssetProfileRecord(
                id=str(uuid.uuid4()),
                organization_id=run.organization_id,
                asset_id=asset.id,
                run_id=run.id,
                strategy=table.strategy,
                is_exact=table.is_exact,
                row_count=table.row_count,
                column_count=table.column_count,
                schema_fingerprint=table.schema_fingerprint,
                profile_json=table.model_dump(mode="json"),
                duration_ms=table.duration_ms,
                created_at=now,
            ),
            SchemaSnapshotRecord(
                id=str(uuid.uuid4()),
                asset_id=asset.id,
                fingerprint=result.schema_snapshot.fingerprint,
                schema_json=schema_json,
                observed_at=now,
            ),
        )
        self.repo.finish_run(
            run.id,
            RunStatus.SUCCEEDED.value,
            {
                "row_count": table.row_count,
                "column_count": table.column_count,
                "strategy": table.strategy,
                "is_exact": table.is_exact,
                "duration_ms": table.duration_ms,
            },
            now,
        )
        self.repo.commit()

    # ---- validation ----
    def _run_validation(self, run: Run) -> None:
        if not run.asset_id or not run.contract_version_id:
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="invalid_run",
                error_message="Validation run is missing asset or contract version",
            )
            return
        version = self.repo.get_contract_version_for_worker(run.contract_version_id)
        if version is None:
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="contract_version_not_found",
                error_message="Contract version no longer exists",
            )
            return
        try:
            spec = parse_contract_spec(version.spec_json)
            plan = compile_contract(spec, contract_version=version.version)
        except Exception:
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="invalid_contract",
                error_message="Stored contract version is invalid",
            )
            return
        asset = self.repo.get_asset_for_worker(run.asset_id)
        if asset is None or asset.organization_id != run.organization_id:
            self._finish(
                run,
                RunStatus.FAILED,
                error_code="asset_not_found",
                error_message="Asset no longer exists",
            )
            return
        check_id_by_key = {c.check_key: c.id for c in version.checks}
        if self._cancel_requested(run):
            return
        source = self._load_source(asset.data_source_id, run.organization_id)
        started_at = _now()
        ref = _asset_ref(asset)
        outcomes: list[tuple[PlannedCheck, CheckOutcome]] = []
        pending_observations: list[tuple[MetricObservation, BaselineModel | None]] = []
        connector = self.provider.open(source)
        try:
            for planned in plan.checks:
                if not planned.enabled:
                    continue
                if self._cancel_requested(run):
                    return
                if planned.rule_type == "referential_integrity":
                    ref_name = planned.compiled.params.get("references_asset")
                    ref_asset = (
                        self.repo.find_asset_by_qualified_name(
                            run.organization_id, ref_name, data_source_id=asset.data_source_id
                        )
                        if isinstance(ref_name, str)
                        else None
                    )
                    if ref_asset is None:
                        other_source_asset = (
                            self.repo.find_asset_by_qualified_name(run.organization_id, ref_name)
                            if isinstance(ref_name, str)
                            else None
                        )
                        if other_source_asset is not None:
                            outcomes.append(
                                (
                                    planned,
                                    CheckOutcome(
                                        status=CheckStatus.ERROR,
                                        error_code="reference_cross_source",
                                        message=(
                                            "referential_integrity requires the referenced asset to belong "
                                            "to the same data source."
                                        ),
                                    ),
                                )
                            )
                        else:
                            outcomes.append(
                                (
                                    planned,
                                    CheckOutcome(
                                        status=CheckStatus.ERROR,
                                        error_code="reference_not_found",
                                        message=f"Referenced asset '{ref_name}' was not found in this workspace.",
                                    ),
                                )
                            )
                        self._heartbeat(run)
                        continue
                drift_previous: MetricObservation | None = None
                compiled_check = planned.compiled
                if planned.rule_type in DRIFT_RULES:
                    column = str(planned.compiled.params.get("column") or "")
                    params = planned.compiled.params
                    explicit_bounds = (
                        params.get("min") is not None and params.get("max") is not None
                    )
                    if column:
                        previous_rows = self.repo.list_metric_observations(
                            asset.id,
                            f"histogram:{column}",
                            limit=10,
                            before=started_at,
                            valid_only=True,
                        )
                        for candidate in reversed(previous_rows):
                            payload = candidate.value_json
                            if (
                                isinstance(payload, dict)
                                and payload.get("counts") is not None
                                and payload.get("drift") is not True
                            ):
                                drift_previous = candidate
                                break
                    if (
                        not explicit_bounds
                        and drift_previous is not None
                        and isinstance(drift_previous.value_json, dict)
                    ):
                        base = drift_previous.value_json
                        lo_b, hi_b = base.get("lo"), base.get("hi")
                        if (
                            isinstance(lo_b, (int, float))
                            and isinstance(hi_b, (int, float))
                            and hi_b > lo_b
                        ):
                            injected = dict(params)
                            injected["baseline_bounds"] = {"lo": lo_b, "hi": hi_b}
                            compiled_check = planned.compiled.model_copy(
                                update={"params": injected}
                            )
                outcome = connector.execute_check(
                    ref,
                    compiled_check,
                    ExecutionOptions(timeout_seconds=planned.timeout_seconds),
                )
                final_outcome = outcome
                if planned.rule_type in DRIFT_RULES:
                    drift_outcome, snapshot, observation = self._evaluate_drift(
                        planned, drift_previous, outcome, asset.id, run, started_at
                    )
                    final_outcome = drift_outcome
                    if observation is not None:
                        pending_observations.append((observation, snapshot))
                elif planned.rule_type in ANOMALY_METRIC_RULES:
                    metric_outcome, snapshot, observation = self._evaluate_anomaly(
                        planned, outcome, asset.id, run, started_at
                    )
                    final_outcome = metric_outcome
                    if observation is not None:
                        pending_observations.append((observation, snapshot))
                outcomes.append((planned, final_outcome))
                self._heartbeat(run)
        finally:
            connector.close()

        if self._cancel_requested(run):
            return

        now = _now()
        result_rows: list[CheckResult] = []
        for planned, outcome in outcomes:
            result_rows.append(
                CheckResult(
                    id=str(uuid.uuid4()),
                    run_id=run.id,
                    check_id=check_id_by_key.get(planned.check_id),
                    check_key=planned.check_id,
                    rule_type=planned.rule_type,
                    name=planned.name,
                    severity=planned.severity.value,
                    status=outcome.status.value,
                    observed_json=outcome.observed,
                    expected_json=outcome.expected,
                    message=outcome.message,
                    duration_ms=outcome.duration_ms,
                    error_code=outcome.error_code,
                    created_at=now,
                )
            )
        self.repo.save_check_results(run.id, result_rows)

        for observation, baseline in pending_observations:
            self.repo.add_metric_observation(observation)
            if baseline is not None:
                self.repo.upsert_baseline_model(
                    observation.asset_id,
                    observation.metric_key,
                    baseline.strategy,
                    baseline.config_json,
                    baseline.snapshot_json,
                    baseline.version,
                    now,
                )

        self._update_incidents(run, asset, outcomes, check_id_by_key, now)

        unresolved = self.repo.list_unresolved_incidents_for_asset(asset.id)
        had_error = any(o.status == CheckStatus.ERROR for _, o in outcomes)
        if unresolved:
            health = health_from_severities([Severity(i.severity) for i in unresolved])
        elif had_error:
            health = HealthStatus.WARNING
        else:
            health = HealthStatus.HEALTHY
        self.repo.update_asset_health(asset.id, health.value, now, None, now)

        summary = summarize_outcomes(outcomes)
        self.repo.finish_run(run.id, RunStatus.SUCCEEDED.value, summary, now)
        self.repo.commit()

    def _evaluate_drift(
        self,
        planned: PlannedCheck,
        previous: MetricObservation | None,
        outcome: CheckOutcome,
        asset_id: str,
        run: Run,
        observed_at: datetime,
    ) -> tuple[CheckOutcome, BaselineModel | None, MetricObservation | None]:
        if outcome.status == CheckStatus.ERROR:
            return outcome, None, None
        column = str(planned.compiled.params.get("column") or "")
        if not column:
            return (
                CheckOutcome(
                    status=CheckStatus.ERROR,
                    error_code="missing_metric_value",
                    message="distribution_drift requires a column.",
                    expected=outcome.expected,
                    duration_ms=outcome.duration_ms,
                ),
                None,
                None,
            )
        history: list[dict[str, Any]] = []
        if previous is not None and isinstance(previous.value_json, dict):
            hist = dict(previous.value_json)
            hist["observed_at"] = previous.observed_at.isoformat()
            history.append(hist)
        final_outcome, snapshot = evaluate_distribution_drift(
            planned.compiled.params, outcome, history, observed_at
        )
        merged = final_outcome.observed
        raw_histogram = {
            key: merged.get(key)
            for key in (
                "column",
                "lo",
                "hi",
                "bins",
                "counts",
                "non_null_count",
                "row_count",
                "min_value",
                "max_value",
            )
        }
        raw_histogram["observed_at"] = observed_at.isoformat()
        raw_histogram["drift"] = merged.get("is_drift")
        raw_histogram["warmup"] = merged.get("warmup")
        metric_key = f"histogram:{column}"
        observation = MetricObservation(
            id=str(uuid.uuid4()),
            organization_id=run.organization_id,
            asset_id=asset_id,
            metric_key=metric_key,
            value_numeric=None,
            value_json=raw_histogram,
            observed_at=observed_at,
            run_id=run.id,
            is_valid=final_outcome.status != CheckStatus.ERROR,
        )
        baseline = BaselineModel(
            id=str(uuid.uuid4()),
            asset_id=asset_id,
            metric_key=metric_key,
            strategy="distribution_drift",
            config_json=dict(snapshot.get("config") or {}),
            snapshot_json=snapshot,
            version=str(snapshot.get("version", "")),
            updated_at=observed_at,
        )
        return final_outcome, baseline, observation

    def _evaluate_anomaly(
        self,
        planned: PlannedCheck,
        outcome: CheckOutcome,
        asset_id: str,
        run: Run,
        observed_at: datetime,
    ) -> tuple[CheckOutcome, BaselineModel | None, MetricObservation | None]:
        if outcome.status == CheckStatus.ERROR:
            return outcome, None, None
        metric_key = str(outcome.observed.get("metric") or "")
        value = outcome.observed.get("value")
        if not metric_key or value is None:
            return (
                CheckOutcome(
                    status=CheckStatus.ERROR,
                    error_code="missing_metric_value",
                    message="Anomaly metric query returned no value.",
                    expected=outcome.expected,
                    duration_ms=outcome.duration_ms,
                ),
                None,
                None,
            )
        baseline_cfg = planned.compiled.params.get("baseline") or {}
        lookback = int(baseline_cfg.get("lookback_runs", 28))
        history_rows = self.repo.list_metric_observations(
            asset_id, metric_key, limit=max(lookback * 10, 200), before=observed_at, valid_only=True
        )
        history = [
            Observation(
                observed_at=row.observed_at,
                value=float(row.value_numeric or 0.0),
                is_valid=row.is_valid,
            )
            for row in history_rows
            if row.value_numeric is not None
        ]
        final_outcome, snapshot_dict = evaluate_anomaly_check(
            planned.compiled.params, outcome, history, observed_at
        )
        valid = final_outcome.status != CheckStatus.ERROR
        observation = MetricObservation(
            id=str(uuid.uuid4()),
            organization_id=run.organization_id,
            asset_id=asset_id,
            metric_key=metric_key,
            value_numeric=float(value),
            value_json={"observed": final_outcome.observed},
            observed_at=observed_at,
            run_id=run.id,
            is_valid=valid,
        )
        baseline: BaselineModel | None = None
        if snapshot_dict:
            strategy = str(baseline_cfg.get("strategy", "rolling_median_mad"))
            baseline = BaselineModel(
                id=str(uuid.uuid4()),
                asset_id=asset_id,
                metric_key=metric_key,
                strategy=strategy,
                config_json=dict(baseline_cfg),
                snapshot_json=snapshot_dict,
                version=str(snapshot_dict.get("version", "")),
                updated_at=observed_at,
            )
        return final_outcome, baseline, observation

    def _update_incidents(
        self,
        run: Run,
        asset: Any,
        outcomes: list[tuple[PlannedCheck, CheckOutcome]],
        check_id_by_key: dict[str, str],
        now: datetime,
    ) -> None:
        for planned, outcome in outcomes:
            fingerprint = incident_fingerprint(asset.id, planned.check_id)
            existing = self.repo.find_unresolved_incident(asset.id, fingerprint)
            if outcome.status == CheckStatus.FAILED:
                if existing is not None:
                    self.repo.update_incident_recurrence(
                        existing.id,
                        run.id,
                        outcome.observed,
                        outcome.expected,
                        outcome.message,
                        planned.severity.value,
                        now,
                    )
                    self.repo.add_incident_event(
                        IncidentEvent(
                            id=str(uuid.uuid4()),
                            incident_id=existing.id,
                            event_type=IncidentEventType.RECURRED.value,
                            actor_id=None,
                            payload_safe_json={
                                "run_id": run.id,
                                "observed": outcome.observed,
                                "expected": outcome.expected,
                                "message": outcome.message,
                            },
                            created_at=now,
                        )
                    )
                else:
                    incident = Incident(
                        id=str(uuid.uuid4()),
                        organization_id=run.organization_id,
                        asset_id=asset.id,
                        check_id=check_id_by_key.get(planned.check_id),
                        check_key=planned.check_id,
                        fingerprint=fingerprint,
                        title=f"{planned.name} failed on {asset.qualified_name}",
                        severity=planned.severity.value,
                        state=IncidentState.OPEN.value,
                        first_seen_at=now,
                        last_seen_at=now,
                        resolved_at=None,
                        acknowledged_at=None,
                        acknowledged_by=None,
                        resolution_note=None,
                        current_run_id=run.id,
                        observed_json=outcome.observed,
                        expected_json=outcome.expected,
                        explanation=outcome.message,
                        event_count=1,
                        created_at=now,
                        updated_at=now,
                    )
                    self.repo.create_incident(
                        incident,
                        IncidentEvent(
                            id=str(uuid.uuid4()),
                            incident_id=incident.id,
                            event_type=IncidentEventType.OPENED.value,
                            actor_id=None,
                            payload_safe_json={
                                "run_id": run.id,
                                "observed": outcome.observed,
                                "expected": outcome.expected,
                                "message": outcome.message,
                                "severity": planned.severity.value,
                            },
                            created_at=now,
                        ),
                    )
                    for channel in iterate_enabled_channels(self.repo, run.organization_id):
                        self.repo.ensure_delivery(incident.id, channel.id, "OPENED", now)
            elif outcome.status == CheckStatus.PASSED and existing is not None:
                self.repo.update_incident_state(
                    existing.id,
                    IncidentState.RESOLVED.value,
                    now,
                    resolution_note=f"Auto-resolved: check passed in run {run.id}",
                    resolved_at=now,
                )
                self.repo.add_incident_event(
                    IncidentEvent(
                        id=str(uuid.uuid4()),
                        incident_id=existing.id,
                        event_type=IncidentEventType.AUTO_RESOLVED.value,
                        actor_id=None,
                        payload_safe_json={"run_id": run.id, "message": outcome.message},
                        created_at=now,
                    )
                )
