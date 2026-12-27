from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from datasentinel_contracts import (
    ContractIssue,
    ContractSpec,
    ContractValidationError,
    dump_contract_json,
    parse_contract_json,
    parse_contract_spec,
    parse_contract_yaml,
)
from datasentinel_domain.enums import ContractStatus, Permission
from datasentinel_domain.errors import ConflictError, NotFoundError, RuleError

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.models import (
    CheckDef,
    Contract,
    ContractVersion,
    DataAsset,
    Page,
    Principal,
)
from datasentinel_application.ports import Repository
from datasentinel_application.transactions import transactional_service


def _now() -> datetime:
    return datetime.now(UTC)


def check_defs_from_spec(spec: ContractSpec) -> list[CheckDef]:
    defs: list[CheckDef] = []
    for index, check in enumerate(spec.checks):
        defs.append(
            CheckDef(
                id=str(uuid.uuid4()),
                check_key=check.id,
                rule_type=check.type.value,
                config_json=check.storage_dict(),
                severity=check.severity.value,
                enabled=check.enabled,
                name=check.name,
                owner=check.owner,
                remediation=check.remediation,
                description=check.description,
                sort_order=index,
            )
        )
    return defs


def parse_contract_text(text: str, fmt: str = "yaml") -> ContractSpec:
    """Parse a contract document; syntax/schema issues raise ContractValidationError."""
    return parse_contract_json(text) if fmt == "json" else parse_contract_yaml(text)


def validate_contract_text(text: str, fmt: str = "yaml") -> dict[str, Any]:
    """Parse + validate draft contract text. Returns a structured report; never raises for bad input."""
    try:
        spec = parse_contract_text(text, fmt)
    except ContractValidationError as exc:
        return {"valid": False, "errors": [issue.as_dict() for issue in exc.issues], "spec": None}
    return {
        "valid": True,
        "errors": [],
        "spec": dump_contract_json(spec),
    }


@transactional_service
class ContractService:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def _consistent_asset(
        self, organization_id: str, asset_id: str, spec: ContractSpec
    ) -> DataAsset:
        asset = self.repo.get_asset(organization_id, asset_id)
        if asset is None:
            raise NotFoundError("Asset not found")
        source = self.repo.get_data_source(organization_id, asset.data_source_id)
        if source is None:
            raise NotFoundError("Asset source not found")
        issues: list[ContractIssue] = []
        if spec.asset.source != source.name:
            issues.append(
                ContractIssue(
                    "asset.source", f"Expected source '{source.name}' for the selected asset"
                )
            )
        if spec.asset.name != asset.qualified_name:
            issues.append(
                ContractIssue(
                    "asset.name",
                    f"Expected asset name '{asset.qualified_name}' for the selected asset",
                )
            )
        if issues:
            raise ContractValidationError(issues)
        return asset

    def create(
        self, principal: Principal, asset_id: str, name: str, text: str, fmt: str = "yaml"
    ) -> Contract:
        spec = parse_contract_text(text, fmt)
        require_permission(principal, Permission.CONTRACTS_WRITE)
        name = (name or "").strip()
        if not name or len(name) > 160:
            raise RuleError("Contract name is required and must be at most 160 characters")
        asset = self._consistent_asset(principal.organization_id, asset_id, spec)
        now = _now()
        try:
            contract = self.repo.create_contract(
                principal.organization_id,
                asset_id,
                name,
                dump_contract_json(spec),
                check_defs_from_spec(spec),
                principal.user_id,
                now,
            )
        except ConflictError:
            raise
        self._apply_asset_metadata(asset, spec, now)
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "contract.created",
            "contract",
            contract.id,
            {"name": name, "asset_id": asset_id, "version": 1, "checks": len(spec.checks)},
            now=now,
        )
        self.repo.commit()
        return contract

    def update(
        self,
        principal: Principal,
        contract_id: str,
        text: str,
        fmt: str = "yaml",
        name: str | None = None,
    ) -> Contract:
        spec = parse_contract_text(text, fmt)
        require_permission(principal, Permission.CONTRACTS_WRITE)
        contract = self.repo.get_contract(principal.organization_id, contract_id)
        if contract is None:
            raise NotFoundError("Contract not found")
        asset = self._consistent_asset(principal.organization_id, contract.asset_id, spec)
        now = _now()
        if name is not None:
            name = name.strip()
            if not name or len(name) > 160:
                raise RuleError("Contract name must be 1-160 characters")
        if (
            name is not None
            and name != contract.name
            and self._name_taken(
                principal.organization_id, contract.asset_id, name, exclude_id=contract.id
            )
        ):
            raise ConflictError("A contract with this name already exists for the asset")
        version = self.repo.add_contract_version(
            contract_id,
            dump_contract_json(spec),
            check_defs_from_spec(spec),
            principal.user_id,
            now,
        )
        if name is not None:
            contract = self.repo.rename_contract(contract_id, name, now) or contract
        self._apply_asset_metadata(asset, spec, now)
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "contract.version_created",
            "contract",
            contract_id,
            {"version": version.version, "checks": len(spec.checks), "renamed": name is not None},
            now=now,
        )
        self.repo.commit()
        updated = self.repo.get_contract(principal.organization_id, contract_id)
        assert updated is not None
        return updated

    def _name_taken(self, org_id: str, asset_id: str, name: str, exclude_id: str) -> bool:
        page = self.repo.list_contracts(
            org_id, asset_id=asset_id, status=None, limit=200, cursor=None
        )
        return any(c.name == name and c.id != exclude_id for c in page.items)

    def _apply_asset_metadata(self, asset: DataAsset, spec: ContractSpec, now: datetime) -> None:
        if spec.asset.owner is None and not spec.asset.tags and spec.asset.description is None:
            return
        self.repo.update_asset_metadata(
            asset.organization_id,
            asset.id,
            spec.asset.owner if spec.asset.owner is not None else asset.owner,
            spec.asset.tags if spec.asset.tags else asset.tags,
            spec.asset.description if spec.asset.description is not None else asset.description,
            now,
        )

    def set_status(self, principal: Principal, contract_id: str, status: str) -> Contract:
        require_permission(principal, Permission.CONTRACTS_WRITE)
        try:
            new_status = ContractStatus(status.upper())
        except ValueError as exc:
            raise RuleError("status must be ACTIVE or DISABLED") from exc
        existing = self.repo.get_contract(principal.organization_id, contract_id)
        if existing is None:
            raise NotFoundError("Contract not found")
        if existing.status == new_status.value:
            return existing
        now = _now()
        updated = self.repo.set_contract_status(contract_id, new_status.value, now)
        if updated is None:
            raise NotFoundError("Contract not found")
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "contract.status_changed",
            "contract",
            contract_id,
            {"old_status": existing.status, "new_status": new_status.value},
            now=now,
        )
        self.repo.commit()
        refreshed = self.repo.get_contract(principal.organization_id, contract_id)
        assert refreshed is not None
        return refreshed

    def list(
        self,
        principal: Principal,
        *,
        asset_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Page[Contract]:
        require_permission(principal, Permission.CONTRACTS_READ)
        return self.repo.list_contracts(
            principal.organization_id, asset_id=asset_id, status=status, limit=limit, cursor=cursor
        )

    def get(self, principal: Principal, contract_id: str) -> Contract:
        require_permission(principal, Permission.CONTRACTS_READ)
        contract = self.repo.get_contract(principal.organization_id, contract_id)
        if contract is None:
            raise NotFoundError("Contract not found")
        return contract

    def versions(
        self, principal: Principal, contract_id: str, limit: int = 50, cursor: str | None = None
    ) -> Page[ContractVersion]:
        require_permission(principal, Permission.CONTRACTS_READ)
        contract = self.repo.get_contract(principal.organization_id, contract_id)
        if contract is None:
            raise NotFoundError("Contract not found")
        return self.repo.list_contract_versions(contract_id, limit, cursor)

    def validate_draft(self, principal: Principal, text: str, fmt: str = "yaml") -> dict[str, Any]:
        require_permission(principal, Permission.CONTRACTS_READ)
        return validate_contract_text(text, fmt)

    def validate_for_contract(
        self, principal: Principal, contract_id: str, text: str, fmt: str = "yaml"
    ) -> dict[str, Any]:
        require_permission(principal, Permission.CONTRACTS_READ)
        contract = self.repo.get_contract(principal.organization_id, contract_id)
        if contract is None:
            raise NotFoundError("Contract not found")
        report = validate_contract_text(text, fmt)
        if report["valid"]:
            spec = parse_contract_spec(report["spec"])
            try:
                self._consistent_asset(principal.organization_id, contract.asset_id, spec)
            except ContractValidationError as exc:
                report = {
                    "valid": False,
                    "errors": [i.as_dict() for i in exc.issues],
                    "spec": report["spec"],
                }
        return report
