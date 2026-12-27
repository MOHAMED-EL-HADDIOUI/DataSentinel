from __future__ import annotations

import uuid
from datetime import UTC, datetime

from datasentinel_connectors_base.models import ProfileOptions
from datasentinel_domain.enums import (
    TERMINAL_RUN_STATUSES,
    ContractStatus,
    Permission,
    RunKind,
    RunStatus,
    RunTrigger,
)
from datasentinel_domain.errors import ConflictError, NotFoundError, RuleError

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.models import CheckResult, Page, Principal, Run
from datasentinel_application.ports import Repository
from datasentinel_application.transactions import transactional_service


def _now() -> datetime:
    return datetime.now(UTC)


def _parse_trigger(trigger_type: str) -> str:
    try:
        return RunTrigger(trigger_type).value
    except ValueError as exc:
        raise RuleError("Invalid trigger type") from exc


@transactional_service
class RunService:
    def __init__(self, repo: Repository, *, run_max_attempts: int = 3) -> None:
        self.repo = repo
        self.run_max_attempts = run_max_attempts

    def create_validation_run(
        self,
        principal: Principal,
        contract_id: str,
        *,
        trigger_type: str = RunTrigger.MANUAL.value,
        idempotency_key: str | None = None,
    ) -> tuple[Run, bool]:
        require_permission(principal, Permission.RUNS_CREATE)
        contract = self.repo.get_contract(principal.organization_id, contract_id)
        if contract is None:
            raise NotFoundError("Contract not found")
        if contract.status != ContractStatus.ACTIVE.value:
            raise ConflictError("Contract is disabled; enable it before running checks")
        if contract.current is None:
            raise ConflictError("Contract has no published version")
        idem: str | None = None
        if idempotency_key is not None:
            key = idempotency_key.strip()
            if not key or len(key) > 100:
                raise RuleError("Idempotency-Key must be 1-100 characters")
            idem = f"api:{principal.organization_id}:{key}"
        now = _now()
        run = Run(
            id=str(uuid.uuid4()),
            organization_id=principal.organization_id,
            asset_id=contract.asset_id,
            contract_version_id=contract.current.id,
            kind=RunKind.VALIDATION.value,
            trigger_type=_parse_trigger(trigger_type),
            status=RunStatus.QUEUED.value,
            idempotency_key=idem,
            attempt_count=0,
            max_attempts=self.run_max_attempts,
            cancel_requested=False,
            queued_at=now,
            started_at=None,
            finished_at=None,
            heartbeat_at=None,
            error_code=None,
            error_message=None,
            summary_json={},
            params_json={"contract_id": contract.id},
            created_by=principal.user_id,
            created_at=now,
        )
        created, was_created = self.repo.create_run(run)
        if was_created:
            self.repo.commit()
        return created, was_created

    def create_profile_run(
        self, principal: Principal, asset_id: str, options: ProfileOptions | None = None
    ) -> Run:
        require_permission(principal, Permission.PROFILE_RUN)
        asset = self.repo.get_asset(principal.organization_id, asset_id)
        if asset is None:
            raise NotFoundError("Asset not found")
        opts = options or ProfileOptions()
        now = _now()
        run = Run(
            id=str(uuid.uuid4()),
            organization_id=principal.organization_id,
            asset_id=asset_id,
            contract_version_id=None,
            kind=RunKind.PROFILE.value,
            trigger_type=RunTrigger.MANUAL.value,
            status=RunStatus.QUEUED.value,
            idempotency_key=None,
            attempt_count=0,
            max_attempts=self.run_max_attempts,
            cancel_requested=False,
            queued_at=now,
            started_at=None,
            finished_at=None,
            heartbeat_at=None,
            error_code=None,
            error_message=None,
            summary_json={},
            params_json={"asset_id": asset_id, "options": opts.model_dump(mode="json")},
            created_by=principal.user_id,
            created_at=now,
        )
        created, _ = self.repo.create_run(run)
        self.repo.commit()
        return created

    def list(
        self,
        principal: Principal,
        *,
        kind: str | None = None,
        status: str | None = None,
        asset_id: str | None = None,
        contract_version_id: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Page[Run]:
        require_permission(principal, Permission.RUNS_READ)
        return self.repo.list_runs(
            principal.organization_id,
            kind=kind,
            status=status,
            asset_id=asset_id,
            contract_version_id=contract_version_id,
            limit=limit,
            cursor=cursor,
        )

    def get(self, principal: Principal, run_id: str) -> Run:
        require_permission(principal, Permission.RUNS_READ)
        run = self.repo.get_run(principal.organization_id, run_id)
        if run is None:
            raise NotFoundError("Run not found")
        return run

    def results(self, principal: Principal, run_id: str) -> list[CheckResult]:
        require_permission(principal, Permission.RUNS_READ)
        run = self.repo.get_run(principal.organization_id, run_id)
        if run is None:
            raise NotFoundError("Run not found")
        return self.repo.list_check_results(run_id)

    def cancel(self, principal: Principal, run_id: str) -> Run:
        require_permission(principal, Permission.RUNS_CANCEL)
        run = self.repo.get_run(principal.organization_id, run_id)
        if run is None:
            raise NotFoundError("Run not found")
        if RunStatus(run.status) in TERMINAL_RUN_STATUSES:
            raise ConflictError(f"Run is already {run.status}")
        now = _now()
        updated = self.repo.request_cancel(principal.organization_id, run_id, now)
        if updated is None:
            raise NotFoundError("Run not found")
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "run.cancel_requested",
            "run",
            run_id,
            {"status": updated.status},
            now=now,
        )
        self.repo.commit()
        return updated
