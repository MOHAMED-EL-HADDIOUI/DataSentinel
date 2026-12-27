from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from datasentinel_connectors_base.models import ProfileOptions
from datasentinel_domain.enums import Permission, RunKind, RunStatus, RunTrigger
from datasentinel_domain.errors import NotFoundError, RuleError
from pydantic import ValidationError

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.models import (
    AssetProfileRecord,
    BaselineModel,
    DataAsset,
    Page,
    Principal,
    Run,
    SchemaSnapshotRecord,
)
from datasentinel_application.ports import Repository
from datasentinel_application.transactions import transactional_service


def _now() -> datetime:
    return datetime.now(UTC)


@transactional_service
class AssetService:
    def __init__(self, repo: Repository, *, run_max_attempts: int = 3) -> None:
        self.repo = repo
        self.run_max_attempts = run_max_attempts

    def _asset(self, principal: Principal, asset_id: str) -> DataAsset:
        asset = self.repo.get_asset(principal.organization_id, asset_id)
        if asset is None:
            raise NotFoundError("Asset not found")
        return asset

    def list(
        self,
        principal: Principal,
        *,
        q: str | None = None,
        health: str | None = None,
        source_id: str | None = None,
        asset_type: str | None = None,
        sort: str = "name",
        limit: int = 50,
        cursor: str | None = None,
    ) -> Page[DataAsset]:
        require_permission(principal, Permission.ASSETS_READ)
        if sort not in {"name", "health", "last_discovered", "last_checked"}:
            raise RuleError("Unsupported sort option")
        return self.repo.list_assets(
            principal.organization_id,
            q=q,
            health=health,
            source_id=source_id,
            asset_type=asset_type,
            sort=sort,
            limit=limit,
            cursor=cursor,
        )

    def get(self, principal: Principal, asset_id: str) -> DataAsset:
        require_permission(principal, Permission.ASSETS_READ)
        return self._asset(principal, asset_id)

    def update_metadata(
        self, principal: Principal, asset_id: str, updates: dict[str, object]
    ) -> DataAsset:
        require_permission(principal, Permission.ASSETS_WRITE)
        asset = self._asset(principal, asset_id)
        if not updates:
            return asset

        owner = asset.owner
        tags = list(asset.tags)
        description = asset.description

        if "owner" in updates:
            raw_owner = updates["owner"]
            if raw_owner is None:
                owner = None
            else:
                owner = str(raw_owner).strip() or None
                if owner is not None and len(owner) > 128:
                    raise RuleError("Owner must be at most 128 characters")
        if "tags" in updates:
            raw_tags = updates["tags"]
            if raw_tags is None:
                tags = []
            elif not isinstance(raw_tags, list):
                raise RuleError("Tags must be a list of strings")
            else:
                cleaned: list[str] = []
                for raw in raw_tags:
                    tag = str(raw).strip()
                    if not tag or len(tag) > 64:
                        raise RuleError("Tags must be 1-64 non-blank characters")
                    if tag not in cleaned:
                        cleaned.append(tag)
                if len(cleaned) > 32:
                    raise RuleError("At most 32 tags are allowed")
                tags = cleaned
        if "description" in updates:
            raw_description = updates["description"]
            if raw_description is None:
                description = None
            else:
                description = str(raw_description).strip() or None
                if description is not None and len(description) > 2000:
                    raise RuleError("Description must be at most 2000 characters")

        if owner == asset.owner and tags == asset.tags and description == asset.description:
            return asset

        now = _now()
        updated = self.repo.update_asset_metadata(
            principal.organization_id, asset.id, owner, tags, description, now
        )
        if updated is None:
            raise NotFoundError("Asset not found")
        changes: dict[str, object] = {}
        if owner != asset.owner:
            changes["owner"] = {"from": asset.owner, "to": owner}
        if tags != asset.tags:
            changes["tags"] = {"from": list(asset.tags), "to": tags}
        if description != asset.description:
            changes["description"] = {"from": asset.description, "to": description}
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "asset.metadata_updated",
            "asset",
            asset.id,
            changes,
            now=now,
        )
        self.repo.commit()
        refreshed = self.repo.get_asset(principal.organization_id, asset.id)
        assert refreshed is not None
        return refreshed

    def latest_profile(self, principal: Principal, asset_id: str) -> AssetProfileRecord | None:
        require_permission(principal, Permission.ASSETS_READ)
        self._asset(principal, asset_id)
        return self.repo.get_latest_profile(asset_id)

    def profile_history(
        self, principal: Principal, asset_id: str, limit: int = 30
    ) -> list[AssetProfileRecord]:
        require_permission(principal, Permission.ASSETS_READ)
        self._asset(principal, asset_id)
        return self.repo.list_profiles(asset_id, min(max(limit, 1), 200))

    def schema_history(
        self, principal: Principal, asset_id: str, limit: int = 20
    ) -> list[SchemaSnapshotRecord]:
        require_permission(principal, Permission.ASSETS_READ)
        self._asset(principal, asset_id)
        return self.repo.list_schema_snapshots(asset_id, min(max(limit, 1), 100))

    def baselines(self, principal: Principal, asset_id: str) -> list[BaselineModel]:
        require_permission(principal, Permission.ASSETS_READ)
        self._asset(principal, asset_id)
        return self.repo.list_baseline_models(asset_id)

    def start_profile_run(
        self,
        principal: Principal,
        asset_id: str,
        options: ProfileOptions | dict[str, Any] | None = None,
    ) -> Run:
        try:
            if isinstance(options, ProfileOptions):
                opts = options
            elif options is None:
                opts = ProfileOptions()
            else:
                opts = ProfileOptions.model_validate(options)
        except ValidationError as exc:
            message = str(exc.errors()[0].get("msg") or exc) if exc.errors() else str(exc)
            raise RuleError(message, code="validation_error") from exc
        opts.excluded_columns = [column for column in opts.excluded_columns if column]
        require_permission(principal, Permission.PROFILE_RUN)
        self._asset(principal, asset_id)
        if opts.strategy == "INCREMENTAL":
            column_name = (opts.incremental_column or "").strip()
            if not column_name:
                raise RuleError(
                    "incremental_column is required for the INCREMENTAL profile strategy"
                )
            snapshots = self.repo.list_schema_snapshots(asset_id, 1)
            categories: dict[str, str] = {}
            if snapshots:
                schema_json = snapshots[0].schema_json or {}
                for entry in schema_json.get("columns") or []:
                    if isinstance(entry, dict) and entry.get("name"):
                        categories[str(entry["name"])] = str(entry.get("type_category") or "")
            if column_name not in categories:
                raise RuleError(
                    f"Incremental column '{column_name}' does not exist in the asset schema"
                )
            if categories[column_name] not in {
                "integer",
                "float",
                "decimal",
                "date",
                "timestamp",
            }:
                raise RuleError("Incremental column must be a numeric, date, or timestamp column")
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
