from __future__ import annotations

import base64
import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from datasentinel_application.models import (
    ApiKey,
    AssetProfileRecord,
    AuditEvent,
    BaselineModel,
    CheckDef,
    CheckResult,
    Contract,
    ContractVersion,
    DataAsset,
    DataSource,
    Incident,
    IncidentEvent,
    Invitation,
    LineageEdge,
    LineageNode,
    Membership,
    MetricObservation,
    NotificationChannel,
    NotificationDelivery,
    Organization,
    OutboxEvent,
    Page,
    Run,
    SchemaSnapshotRecord,
    SessionRecord,
    UpsertSummary,
    User,
)
from datasentinel_application.trace_context import current_traceparent
from datasentinel_connectors_base.models import DiscoveredAsset
from datasentinel_domain.enums import (
    TERMINAL_RUN_STATUSES,
    HealthStatus,
    IncidentState,
    LineageNodeType,
    RunStatus,
    SourceStatus,
)
from datasentinel_domain.errors import ConflictError, TransactionConflictError
from sqlalchemy import and_, case, delete, func, or_, select, tuple_, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from datasentinel_persistence.models import (
    ApiKeyRow,
    AssetProfileRow,
    AssetSchemaSnapshotRow,
    AuditEventRow,
    BaselineModelRow,
    CheckResultRow,
    CheckRow,
    ContractRow,
    ContractVersionRow,
    DataAssetRow,
    DataSourceRow,
    IncidentEventRow,
    IncidentRow,
    InvitationRow,
    LineageEdgeRow,
    LineageNodeRow,
    MetricObservationRow,
    NotificationChannelRow,
    NotificationDeliveryRow,
    OrganizationMember,
    OutboxEventRow,
    RunRow,
    SessionRow,
)
from datasentinel_persistence.models import Organization as OrganizationRow
from datasentinel_persistence.models import User as UserRow

T = TypeVar("T")


def _now() -> datetime:
    return datetime.now(UTC)


def _enc_cursor(*parts: str) -> str:
    return base64.urlsafe_b64encode("|".join(parts).encode()).decode().rstrip("=")


def _dec_cursor(cursor: str) -> list[str]:
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode()).decode().split("|")
    except Exception as exc:
        raise ValueError("Invalid pagination cursor") from exc


def _cursor_dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _dto(dc_type: type[T], row: Any, **extra: Any) -> T:
    fields = {f.name for f in dataclasses.fields(dc_type)}  # type: ignore[arg-type]
    data: dict[str, Any] = {}
    for column in row.__table__.columns:
        key = column.key
        if key in fields:
            data[key] = getattr(row, key)
    data.update(extra)
    return dc_type(**data)  # type: ignore[call-arg]


class SqlAlchemyRepository:
    """Concrete Repository adapter. Every method flushes; services commit."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.session: Session = session_factory()

    # ---- unit of work ----
    def commit(self) -> None:
        try:
            self.session.commit()
        except DBAPIError as exc:
            orig = getattr(exc, "orig", None)
            sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
            if not sqlstate:
                diag = getattr(orig, "diag", None)
                sqlstate = getattr(diag, "sqlstate", None)
            if str(sqlstate) in {"40P01", "40001"}:
                self.session.rollback()
                raise TransactionConflictError(
                    "Database transaction conflicted; refresh and retry"
                ) from exc
            raise

    def try_advisory_lock(self, name: str) -> bool:
        """Acquire a session-scoped PostgreSQL advisory lock for scheduler leadership."""
        if self.session.get_bind().dialect.name != "postgresql":
            return True
        acquired = self.session.scalar(
            select(func.pg_try_advisory_lock(func.hashtextextended(name, 0)))
        )
        return bool(acquired)

    def release_advisory_lock(self, name: str) -> None:
        if self.session.get_bind().dialect.name != "postgresql":
            return
        self.session.execute(select(func.pg_advisory_unlock(func.hashtextextended(name, 0))))

    def rollback(self) -> None:
        self.session.rollback()

    def close(self) -> None:
        self.session.close()

    def _flush(self) -> None:
        self.session.flush()

    # ---- organizations / users / members / sessions ----
    def count_users(self) -> int:
        return int(self.session.scalar(select(func.count()).select_from(UserRow)) or 0)

    def create_organization_with_owner(
        self, name: str, slug: str, email: str, display_name: str, password_hash: str, now: datetime
    ) -> tuple[Organization, User, Membership]:
        org = OrganizationRow(id=str(uuid.uuid4()), name=name, slug=slug, created_at=now)
        user = UserRow(
            id=str(uuid.uuid4()),
            email=email.lower(),
            display_name=display_name,
            password_hash=password_hash,
            status="ACTIVE",
            created_at=now,
            updated_at=now,
        )
        member = OrganizationMember(
            organization_id=org.id, user_id=user.id, role="OWNER", created_at=now
        )
        try:
            # Explicit flush order satisfies foreign keys (no ORM relationships are used).
            self.session.add_all([org, user])
            self._flush()
            self.session.add(member)
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("Organization slug or email already exists") from exc
        return _dto(Organization, org), _dto(User, user), _dto(Membership, member)

    def get_user_by_email(self, email: str) -> User | None:
        row = self.session.scalar(select(UserRow).where(UserRow.email == email.lower()))
        return _dto(User, row) if row else None

    def get_user(self, user_id: str) -> User | None:
        row = self.session.get(UserRow, user_id)
        return _dto(User, row) if row else None

    def update_user_display_name(
        self, user_id: str, display_name: str, now: datetime
    ) -> User | None:
        row = self.session.get(UserRow, user_id)
        if row is None:
            return None
        row.display_name = display_name
        row.updated_at = now
        self.session.add(row)
        self._flush()
        return _dto(User, row)

    def create_organization(
        self, name: str, slug: str, owner_user_id: str, now: datetime
    ) -> Organization:
        org = OrganizationRow(id=str(uuid.uuid4()), name=name, slug=slug, created_at=now)
        member = OrganizationMember(
            organization_id=org.id, user_id=owner_user_id, role="OWNER", created_at=now
        )
        try:
            self.session.add(org)
            self._flush()
            self.session.add(member)
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("Organization slug already exists") from exc
        return _dto(Organization, org)

    def get_organization(self, organization_id: str) -> Organization | None:
        row = self.session.get(OrganizationRow, organization_id)
        return _dto(Organization, row) if row else None

    def get_organization_by_slug(self, slug: str) -> Organization | None:
        row = self.session.scalar(select(OrganizationRow).where(OrganizationRow.slug == slug))
        return _dto(Organization, row) if row else None

    def list_organizations(self, limit: int, cursor: str | None) -> Page[Organization]:
        page_limit = max(1, min(int(limit), 500))
        stmt = select(OrganizationRow).order_by(
            OrganizationRow.created_at.asc(), OrganizationRow.id.asc()
        )
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(OrganizationRow.created_at, OrganizationRow.id)
                > (_cursor_dt(created), row_id)
            )
        rows = list(self.session.scalars(stmt.limit(page_limit + 1)))
        next_cursor = None
        if len(rows) > page_limit:
            rows = rows[:page_limit]
            last = rows[-1]
            next_cursor = _enc_cursor(last.created_at.isoformat(), last.id)
        return Page(items=[_dto(Organization, r) for r in rows], next_cursor=next_cursor)

    def update_organization_settings(
        self, organization_id: str, settings_json: dict[str, Any]
    ) -> Organization | None:
        row = self.session.get(OrganizationRow, organization_id)
        if row is None:
            return None
        row.settings_json = dict(settings_json)
        self.session.add(row)
        self._flush()
        return _dto(Organization, row)

    def update_organization_name(self, organization_id: str, name: str) -> Organization | None:
        row = self.session.get(OrganizationRow, organization_id)
        if row is None:
            return None
        row.name = name
        self.session.add(row)
        self._flush()
        return _dto(Organization, row)

    def purge_organization_data(
        self, organization_id: str, cutoffs: dict[str, datetime | None]
    ) -> dict[str, int]:
        """Delete expired org-scoped data according to retention cutoffs (worker use)."""
        counts: dict[str, int] = {
            "completed_runs": 0,
            "outbox_events": 0,
            "asset_profiles": 0,
            "metric_observations": 0,
            "resolved_incidents": 0,
            "audit_events": 0,
            "stale_sessions": 0,
            "stale_invitations": 0,
        }
        terminal = [s.value for s in TERMINAL_RUN_STATUSES]
        runs_cutoff = cutoffs.get("completed_runs")
        if runs_cutoff is not None:
            old_runs = select(RunRow.id).where(
                RunRow.organization_id == organization_id,
                RunRow.status.in_(terminal),
                func.coalesce(RunRow.finished_at, RunRow.created_at) < runs_cutoff,
            )
            # Clear plain-string references before deleting the runs.
            self.session.execute(
                update(IncidentRow)
                .where(IncidentRow.organization_id == organization_id)
                .where(IncidentRow.current_run_id.in_(old_runs))
                .values(current_run_id=None)
            )
            self.session.execute(
                update(AssetProfileRow)
                .where(AssetProfileRow.organization_id == organization_id)
                .where(AssetProfileRow.run_id.in_(old_runs))
                .values(run_id=None)
            )
            res = self.session.execute(
                delete(RunRow).where(
                    RunRow.organization_id == organization_id,
                    RunRow.status.in_(terminal),
                    func.coalesce(RunRow.finished_at, RunRow.created_at) < runs_cutoff,
                )
            )
            counts["completed_runs"] = int(getattr(res, "rowcount", 0) or 0)
        outbox_cutoff = cutoffs.get("outbox_events")
        if outbox_cutoff is not None:
            res = self.session.execute(
                delete(OutboxEventRow).where(
                    OutboxEventRow.organization_id == organization_id,
                    OutboxEventRow.published_at.is_not(None),
                    OutboxEventRow.created_at < outbox_cutoff,
                )
            )
            counts["outbox_events"] = int(getattr(res, "rowcount", 0) or 0)
        profiles_cutoff = cutoffs.get("asset_profiles")
        if profiles_cutoff is not None:
            res = self.session.execute(
                delete(AssetProfileRow).where(
                    AssetProfileRow.organization_id == organization_id,
                    AssetProfileRow.created_at < profiles_cutoff,
                )
            )
            counts["asset_profiles"] = int(getattr(res, "rowcount", 0) or 0)
        obs_cutoff = cutoffs.get("metric_observations")
        if obs_cutoff is not None:
            res = self.session.execute(
                delete(MetricObservationRow).where(
                    MetricObservationRow.organization_id == organization_id,
                    MetricObservationRow.observed_at < obs_cutoff,
                )
            )
            counts["metric_observations"] = int(getattr(res, "rowcount", 0) or 0)
        incidents_cutoff = cutoffs.get("resolved_incidents")
        if incidents_cutoff is not None:
            res = self.session.execute(
                delete(IncidentRow).where(
                    IncidentRow.organization_id == organization_id,
                    IncidentRow.state == IncidentState.RESOLVED.value,
                    IncidentRow.resolved_at.is_not(None),
                    IncidentRow.resolved_at < incidents_cutoff,
                )
            )
            counts["resolved_incidents"] = int(getattr(res, "rowcount", 0) or 0)
        sessions_cutoff = cutoffs.get("stale_sessions")
        if sessions_cutoff is not None:
            res = self.session.execute(
                delete(SessionRow).where(
                    SessionRow.organization_id == organization_id,
                    or_(
                        SessionRow.expires_at < sessions_cutoff,
                        and_(
                            SessionRow.revoked_at.is_not(None),
                            SessionRow.revoked_at < sessions_cutoff,
                        ),
                    ),
                )
            )
            counts["stale_sessions"] = int(getattr(res, "rowcount", 0) or 0)
        invitations_cutoff = cutoffs.get("stale_invitations")
        if invitations_cutoff is not None:
            res = self.session.execute(
                delete(InvitationRow).where(
                    InvitationRow.organization_id == organization_id,
                    or_(
                        InvitationRow.expires_at < invitations_cutoff,
                        and_(
                            InvitationRow.accepted_at.is_not(None),
                            InvitationRow.accepted_at < invitations_cutoff,
                        ),
                        and_(
                            InvitationRow.revoked_at.is_not(None),
                            InvitationRow.revoked_at < invitations_cutoff,
                        ),
                    ),
                )
            )
            counts["stale_invitations"] = int(getattr(res, "rowcount", 0) or 0)
        audit_cutoff = cutoffs.get("audit_events")
        if audit_cutoff is not None:
            res = self.session.execute(
                delete(AuditEventRow).where(
                    AuditEventRow.organization_id == organization_id,
                    AuditEventRow.created_at < audit_cutoff,
                )
            )
            counts["audit_events"] = int(getattr(res, "rowcount", 0) or 0)
        self._flush()
        return counts

    def list_memberships_for_user(self, user_id: str) -> list[tuple[Membership, Organization]]:
        rows = self.session.execute(
            select(OrganizationMember, OrganizationRow)
            .join(OrganizationRow, OrganizationRow.id == OrganizationMember.organization_id)
            .where(OrganizationMember.user_id == user_id)
            .order_by(OrganizationRow.created_at.asc())
        ).all()
        return [(_dto(Membership, m), _dto(Organization, o)) for m, o in rows]

    def get_membership(self, user_id: str, organization_id: str) -> Membership | None:
        row = self.session.get(OrganizationMember, (organization_id, user_id))
        return _dto(Membership, row) if row else None

    def count_members_with_role(self, organization_id: str, role: str) -> int:
        count = self.session.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.role == role,
            )
        )
        return int(count or 0)

    def list_members(self, organization_id: str, limit: int) -> list[tuple[Membership, User]]:
        page_limit = max(1, min(int(limit), 500))
        rows = self.session.execute(
            select(OrganizationMember, UserRow)
            .join(UserRow, UserRow.id == OrganizationMember.user_id)
            .where(OrganizationMember.organization_id == organization_id)
            .order_by(UserRow.created_at.asc(), UserRow.id.asc())
            .limit(page_limit)
        ).all()
        return [(_dto(Membership, m), _dto(User, u)) for m, u in rows]

    def create_member(
        self,
        organization_id: str,
        email: str,
        display_name: str,
        password_hash: str,
        role: str,
        now: datetime,
    ) -> tuple[User, Membership]:
        user = UserRow(
            id=str(uuid.uuid4()),
            email=email.lower(),
            display_name=display_name,
            password_hash=password_hash,
            status="ACTIVE",
            created_at=now,
            updated_at=now,
        )
        member = OrganizationMember(
            organization_id=organization_id, user_id=user.id, role=role, created_at=now
        )
        try:
            self.session.add(user)
            self._flush()
            self.session.add(member)
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("A user with this email already exists") from exc
        return _dto(User, user), _dto(Membership, member)

    def update_member_role(
        self, organization_id: str, user_id: str, role: str
    ) -> Membership | None:
        row = self.session.get(OrganizationMember, (organization_id, user_id))
        if row is None:
            return None
        row.role = role
        self._flush()
        return _dto(Membership, row)

    def create_invitation(
        self,
        organization_id: str,
        email: str,
        role: str,
        token_hash: str,
        created_by: str | None,
        expires_at: datetime,
        now: datetime,
    ) -> Invitation:
        row = InvitationRow(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            email=email.lower(),
            role=role,
            token_hash=token_hash,
            created_by=created_by,
            expires_at=expires_at,
            accepted_at=None,
            revoked_at=None,
            created_at=now,
        )
        self.session.add(row)
        try:
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError(
                "A pending invitation for this email already exists in this workspace"
            ) from exc
        return _dto(Invitation, row)

    def get_invitation(self, organization_id: str, invitation_id: str) -> Invitation | None:
        row = self.session.scalar(
            select(InvitationRow).where(
                InvitationRow.organization_id == organization_id,
                InvitationRow.id == invitation_id,
            )
        )
        return _dto(Invitation, row) if row else None

    def get_invitation_by_token_hash(self, token_hash: str) -> Invitation | None:
        row = self.session.scalar(
            select(InvitationRow).where(InvitationRow.token_hash == token_hash)
        )
        return _dto(Invitation, row) if row else None

    def list_invitations(self, organization_id: str, limit: int) -> list[Invitation]:
        rows = self.session.scalars(
            select(InvitationRow)
            .where(InvitationRow.organization_id == organization_id)
            .order_by(InvitationRow.created_at.desc(), InvitationRow.id.desc())
            .limit(limit)
        )
        return [_dto(Invitation, r) for r in rows]

    def find_pending_invitation(
        self, organization_id: str, email: str, now: datetime
    ) -> Invitation | None:
        row = self.session.scalar(
            select(InvitationRow).where(
                InvitationRow.organization_id == organization_id,
                InvitationRow.email == email.lower(),
                InvitationRow.accepted_at.is_(None),
                InvitationRow.revoked_at.is_(None),
                InvitationRow.expires_at > now,
            )
        )
        return _dto(Invitation, row) if row else None

    def revoke_invitation(
        self, organization_id: str, invitation_id: str, now: datetime
    ) -> Invitation | None:
        row = self.session.scalar(
            select(InvitationRow).where(
                InvitationRow.organization_id == organization_id,
                InvitationRow.id == invitation_id,
                InvitationRow.accepted_at.is_(None),
                InvitationRow.revoked_at.is_(None),
            )
        )
        if row is None:
            return None
        row.revoked_at = now
        self.session.add(row)
        self._flush()
        return _dto(Invitation, row)

    def accept_invitation_record(self, invitation_id: str, now: datetime) -> bool:
        result = self.session.execute(
            update(InvitationRow)
            .where(
                InvitationRow.id == invitation_id,
                InvitationRow.accepted_at.is_(None),
                InvitationRow.revoked_at.is_(None),
                InvitationRow.expires_at > now,
            )
            .values(accepted_at=now)
        )
        return bool(getattr(result, "rowcount", 0))

    def add_existing_user_membership(
        self, organization_id: str, user_id: str, role: str, now: datetime
    ) -> Membership | None:
        if self.get_membership(user_id, organization_id) is not None:
            return None
        member = OrganizationMember(
            organization_id=organization_id, user_id=user_id, role=role, created_at=now
        )
        self.session.add(member)
        try:
            self._flush()
        except IntegrityError:
            self.rollback()
            return None
        return _dto(Membership, member)

    def create_session(
        self,
        user_id: str,
        organization_id: str,
        token_hash: str,
        expires_at: datetime,
        now: datetime,
    ) -> SessionRecord:
        row = SessionRow(
            id=str(uuid.uuid4()),
            user_id=user_id,
            organization_id=organization_id,
            token_hash=token_hash,
            expires_at=expires_at,
            created_at=now,
        )
        self.session.add(row)
        self._flush()
        return _dto(SessionRecord, row)

    def get_session_principal(
        self, token_hash: str, now: datetime
    ) -> tuple[SessionRecord, User, Organization, Membership] | None:
        result = self.session.execute(
            select(SessionRow, UserRow, OrganizationRow, OrganizationMember)
            .join(UserRow, UserRow.id == SessionRow.user_id)
            .join(OrganizationRow, OrganizationRow.id == SessionRow.organization_id)
            .join(
                OrganizationMember,
                and_(
                    OrganizationMember.user_id == SessionRow.user_id,
                    OrganizationMember.organization_id == SessionRow.organization_id,
                ),
            )
            .where(
                SessionRow.token_hash == token_hash,
                SessionRow.revoked_at.is_(None),
                SessionRow.expires_at > now,
                UserRow.status == "ACTIVE",
            )
        ).first()
        if result is None:
            return None
        s, u, o, m = result
        return _dto(SessionRecord, s), _dto(User, u), _dto(Organization, o), _dto(Membership, m)

    def revoke_session(self, token_hash: str, now: datetime) -> None:
        self.session.execute(
            update(SessionRow)
            .where(SessionRow.token_hash == token_hash, SessionRow.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    def update_user_password(self, user_id: str, password_hash: str, now: datetime) -> None:
        row = self.session.get(UserRow, user_id)
        if row is None:
            return
        row.password_hash = password_hash
        row.updated_at = now
        self.session.add(row)
        self._flush()

    def revoke_other_sessions(
        self, user_id: str, keep_session_id: str | None, now: datetime
    ) -> int:
        stmt = update(SessionRow).where(
            SessionRow.user_id == user_id,
            SessionRow.revoked_at.is_(None),
            SessionRow.expires_at > now,
        )
        if keep_session_id is not None:
            stmt = stmt.where(SessionRow.id != keep_session_id)
        result = self.session.execute(stmt.values(revoked_at=now))
        self._flush()
        return int(getattr(result, "rowcount", 0) or 0)

    def switch_session_organization(
        self, session_id: str, organization_id: str
    ) -> SessionRecord | None:
        row = self.session.get(SessionRow, session_id)
        if row is None or row.revoked_at is not None:
            return None
        row.organization_id = organization_id
        self.session.add(row)
        self._flush()
        return _dto(SessionRecord, row)

    # ---- API keys ----
    def create_api_key(
        self,
        organization_id: str,
        name: str,
        key_prefix: str,
        key_hash: str,
        scopes: list[str],
        role: str,
        created_by: str | None,
        expires_at: datetime | None,
        now: datetime,
    ) -> ApiKey:
        row = ApiKeyRow(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            name=name,
            key_prefix=key_prefix,
            key_hash=key_hash,
            role=role,
            scopes=list(scopes),
            created_by=created_by,
            expires_at=expires_at,
            created_at=now,
        )
        self.session.add(row)
        self._flush()
        return _dto(ApiKey, row)

    def get_api_key_by_prefix(self, prefix: str) -> ApiKey | None:
        row = self.session.scalar(select(ApiKeyRow).where(ApiKeyRow.key_prefix == prefix))
        return _dto(ApiKey, row) if row else None

    def touch_api_key(self, key_id: str, now: datetime) -> None:
        self.session.execute(
            update(ApiKeyRow).where(ApiKeyRow.id == key_id).values(last_used_at=now)
        )

    def list_api_keys(self, organization_id: str, limit: int, cursor: str | None) -> Page[ApiKey]:
        stmt = select(ApiKeyRow).where(ApiKeyRow.organization_id == organization_id)
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(ApiKeyRow.created_at, ApiKeyRow.id) < (_cursor_dt(created), row_id)
            )
        stmt = stmt.order_by(ApiKeyRow.created_at.desc(), ApiKeyRow.id.desc()).limit(limit + 1)
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = _enc_cursor(rows[-1].created_at.isoformat(), rows[-1].id)
        return Page(items=[_dto(ApiKey, r) for r in rows], next_cursor=next_cursor)

    def revoke_api_key(self, organization_id: str, key_id: str, now: datetime) -> ApiKey | None:
        row = self.session.scalar(
            select(ApiKeyRow).where(
                ApiKeyRow.organization_id == organization_id, ApiKeyRow.id == key_id
            )
        )
        if row is None:
            return None
        if row.revoked_at is None:
            row.revoked_at = now
        self._flush()
        return _dto(ApiKey, row)

    # ---- sources ----
    def create_data_source(
        self,
        organization_id: str,
        name: str,
        source_type: str,
        config_safe_json: dict[str, Any],
        secret_encrypted: str | None,
        created_by: str | None,
        now: datetime,
    ) -> DataSource:
        row = DataSourceRow(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            name=name,
            type=source_type,
            config_safe_json=config_safe_json,
            secret_encrypted=secret_encrypted,
            status=SourceStatus.UNTESTED.value,
            version=1,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        try:
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("A data source with this name already exists") from exc
        return _dto(DataSource, row)

    def list_data_sources(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[DataSource]:
        stmt = select(DataSourceRow).where(DataSourceRow.organization_id == organization_id)
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(DataSourceRow.created_at, DataSourceRow.id) < (_cursor_dt(created), row_id)
            )
        stmt = stmt.order_by(DataSourceRow.created_at.desc(), DataSourceRow.id.desc()).limit(
            limit + 1
        )
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = _enc_cursor(rows[-1].created_at.isoformat(), rows[-1].id)
        return Page(items=[_dto(DataSource, r) for r in rows], next_cursor=next_cursor)

    def get_data_source(self, organization_id: str, source_id: str) -> DataSource | None:
        row = self.session.scalar(
            select(DataSourceRow)
            .where(DataSourceRow.organization_id == organization_id, DataSourceRow.id == source_id)
            .execution_options(populate_existing=True)
        )
        return _dto(DataSource, row) if row else None

    def get_data_source_for_worker(self, source_id: str) -> DataSource | None:
        row = self.session.get(DataSourceRow, source_id)
        return _dto(DataSource, row) if row else None

    def update_data_source(
        self,
        organization_id: str,
        source_id: str,
        expected_version: int,
        name: str | None,
        config_safe_json: dict[str, Any] | None,
        secret_encrypted: str | None,
        now: datetime,
    ) -> DataSource | None:
        values: dict[str, Any] = {
            "version": DataSourceRow.version + 1,
            "status": SourceStatus.UNTESTED.value,
            "last_tested_at": None,
            "updated_at": now,
        }
        if name is not None:
            values["name"] = name
        if config_safe_json is not None:
            values["config_safe_json"] = config_safe_json
        if secret_encrypted is not None:
            values["secret_encrypted"] = secret_encrypted
        try:
            result = self.session.execute(
                update(DataSourceRow)
                .where(
                    DataSourceRow.organization_id == organization_id,
                    DataSourceRow.id == source_id,
                    DataSourceRow.version == expected_version,
                )
                .values(**values)
            )
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("A data source with this name already exists") from exc
        if not getattr(result, "rowcount", 0):
            return None
        return self.get_data_source(organization_id, source_id)

    def set_data_source_status(
        self, source_id: str, status: str, tested_at: datetime | None
    ) -> None:
        row = self.session.get(DataSourceRow, source_id)
        if row is not None:
            row.status = status
            if tested_at is not None:
                row.last_tested_at = tested_at
            self._flush()

    # ---- assets ----
    def _ensure_lineage_node(
        self,
        organization_id: str,
        namespace: str,
        name: str,
        node_type: str,
        asset_id: str | None,
        now: datetime,
    ) -> LineageNodeRow:
        row = self.session.scalar(
            select(LineageNodeRow).where(
                LineageNodeRow.organization_id == organization_id,
                LineageNodeRow.namespace == namespace,
                LineageNodeRow.name == name,
            )
        )
        if row is None:
            row = LineageNodeRow(
                id=str(uuid.uuid4()),
                organization_id=organization_id,
                namespace=namespace,
                name=name,
                node_type=node_type,
                asset_id=asset_id,
                created_at=now,
                updated_at=now,
            )
            self.session.add(row)
            self._flush()
            return row
        changed = False
        if asset_id is not None and row.asset_id is None:
            row.asset_id = asset_id
            changed = True
        if node_type and row.node_type != node_type:
            row.node_type = node_type
            changed = True
        if changed:
            row.updated_at = now
            self._flush()
        return row

    def upsert_assets(
        self,
        organization_id: str,
        source_id: str,
        lineage_namespace: str,
        assets: list[DiscoveredAsset],
        now: datetime,
    ) -> UpsertSummary:
        created = updated = schema_changes = 0
        for discovered in assets:
            row = self.session.scalar(
                select(DataAssetRow).where(
                    DataAssetRow.data_source_id == source_id,
                    DataAssetRow.qualified_name == discovered.qualified_name,
                )
            )
            if row is None:
                row = DataAssetRow(
                    id=str(uuid.uuid4()),
                    organization_id=organization_id,
                    data_source_id=source_id,
                    qualified_name=discovered.qualified_name,
                    namespace=discovered.namespace,
                    asset_type=discovered.asset_type,
                    owner=discovered.owner,
                    tags=list(discovered.tags),
                    description=discovered.description,
                    last_discovered_at=now,
                    health_status=HealthStatus.UNKNOWN.value,
                    created_at=now,
                    updated_at=now,
                )
                self.session.add(row)
                self._flush()
                created += 1
                if discovered.schema_snapshot is not None:
                    self.session.add(
                        AssetSchemaSnapshotRow(
                            id=str(uuid.uuid4()),
                            asset_id=row.id,
                            fingerprint=discovered.schema_snapshot.fingerprint,
                            schema_json=discovered.schema_snapshot.model_dump(mode="json"),
                            observed_at=now,
                        )
                    )
                    row.schema_fingerprint = discovered.schema_snapshot.fingerprint
                    schema_changes += 1
            else:
                updated += 1
                row.namespace = discovered.namespace
                row.asset_type = discovered.asset_type
                row.last_discovered_at = now
                row.updated_at = now
                if discovered.owner is not None:
                    row.owner = discovered.owner
                if discovered.tags:
                    row.tags = list(discovered.tags)
                if discovered.description is not None:
                    row.description = discovered.description
                if (
                    discovered.schema_snapshot is not None
                    and discovered.schema_snapshot.fingerprint != row.schema_fingerprint
                ):
                    self.session.add(
                        AssetSchemaSnapshotRow(
                            id=str(uuid.uuid4()),
                            asset_id=row.id,
                            fingerprint=discovered.schema_snapshot.fingerprint,
                            schema_json=discovered.schema_snapshot.model_dump(mode="json"),
                            observed_at=now,
                        )
                    )
                    row.schema_fingerprint = discovered.schema_snapshot.fingerprint
                    schema_changes += 1
            self._ensure_lineage_node(
                organization_id,
                lineage_namespace,
                discovered.qualified_name,
                LineageNodeType.DATASET.value,
                row.id,
                now,
            )
        self._flush()
        return UpsertSummary(
            discovered=len(assets), created=created, updated=updated, schema_changes=schema_changes
        )

    def list_assets(
        self,
        organization_id: str,
        *,
        q: str | None,
        health: str | None,
        source_id: str | None,
        asset_type: str | None,
        sort: str,
        limit: int,
        cursor: str | None,
    ) -> Page[DataAsset]:
        stmt = select(DataAssetRow).where(DataAssetRow.organization_id == organization_id)
        if q:
            pattern = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(DataAssetRow.qualified_name).like(pattern),
                    func.lower(func.coalesce(DataAssetRow.owner, "")).like(pattern),
                )
            )
        if health:
            stmt = stmt.where(DataAssetRow.health_status == health.upper())
        if source_id:
            stmt = stmt.where(DataAssetRow.data_source_id == source_id)
        if asset_type:
            stmt = stmt.where(DataAssetRow.asset_type == asset_type)
        if sort == "name":
            if cursor:
                parts = _dec_cursor(cursor)
                stmt = stmt.where(
                    tuple_(DataAssetRow.qualified_name, DataAssetRow.id) > (parts[0], parts[1])
                )
            stmt = stmt.order_by(DataAssetRow.qualified_name.asc(), DataAssetRow.id.asc()).limit(
                limit + 1
            )
        elif sort == "health":
            rank = case(
                (DataAssetRow.health_status == HealthStatus.CRITICAL.value, 0),
                (DataAssetRow.health_status == HealthStatus.WARNING.value, 1),
                (DataAssetRow.health_status == HealthStatus.UNKNOWN.value, 2),
                else_=3,
            )
            if cursor:
                parts = _dec_cursor(cursor)
                stmt = stmt.where(
                    tuple_(rank, DataAssetRow.qualified_name, DataAssetRow.id)
                    > (int(parts[0]), parts[1], parts[2])
                )
            stmt = stmt.order_by(
                rank.asc(), DataAssetRow.qualified_name.asc(), DataAssetRow.id.asc()
            ).limit(limit + 1)
        elif sort == "last_checked":
            expr = func.coalesce(DataAssetRow.last_successful_check_at, DataAssetRow.created_at)
            if cursor:
                parts = _dec_cursor(cursor)
                stmt = stmt.where(tuple_(expr, DataAssetRow.id) < (_cursor_dt(parts[0]), parts[1]))
            stmt = stmt.order_by(expr.desc(), DataAssetRow.id.desc()).limit(limit + 1)
        else:  # last_discovered
            expr = func.coalesce(DataAssetRow.last_discovered_at, DataAssetRow.created_at)
            if cursor:
                parts = _dec_cursor(cursor)
                stmt = stmt.where(tuple_(expr, DataAssetRow.id) < (_cursor_dt(parts[0]), parts[1]))
            stmt = stmt.order_by(expr.desc(), DataAssetRow.id.desc()).limit(limit + 1)
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            if sort == "name":
                next_cursor = _enc_cursor(last.qualified_name, last.id)
            elif sort == "health":
                rank_val = {
                    HealthStatus.CRITICAL.value: 0,
                    HealthStatus.WARNING.value: 1,
                    HealthStatus.UNKNOWN.value: 2,
                }.get(last.health_status, 3)
                next_cursor = _enc_cursor(str(rank_val), last.qualified_name, last.id)
            elif sort == "last_checked":
                next_cursor = _enc_cursor(
                    (last.last_successful_check_at or last.created_at).isoformat(), last.id
                )
            else:
                next_cursor = _enc_cursor(
                    (last.last_discovered_at or last.created_at).isoformat(), last.id
                )
        return Page(items=[_dto(DataAsset, r) for r in rows], next_cursor=next_cursor)

    def get_asset(self, organization_id: str, asset_id: str) -> DataAsset | None:
        row = self.session.scalar(
            select(DataAssetRow).where(
                DataAssetRow.organization_id == organization_id, DataAssetRow.id == asset_id
            )
        )
        return _dto(DataAsset, row) if row else None

    def get_asset_for_worker(self, asset_id: str) -> DataAsset | None:
        row = self.session.get(DataAssetRow, asset_id)
        return _dto(DataAsset, row) if row else None

    def find_asset_by_qualified_name(
        self, organization_id: str, qualified_name: str, *, data_source_id: str | None = None
    ) -> DataAsset | None:
        stmt = select(DataAssetRow).where(
            DataAssetRow.organization_id == organization_id,
            DataAssetRow.qualified_name == qualified_name,
        )
        if data_source_id is not None:
            stmt = stmt.where(DataAssetRow.data_source_id == data_source_id)
        row = self.session.scalar(stmt.order_by(DataAssetRow.created_at.asc()).limit(1))
        return _dto(DataAsset, row) if row else None

    def update_asset_health(
        self,
        asset_id: str,
        health: str,
        last_successful_check_at: datetime | None,
        schema_fingerprint: str | None,
        now: datetime,
    ) -> None:
        row = self.session.get(DataAssetRow, asset_id)
        if row is None:
            return
        row.health_status = health
        if last_successful_check_at is not None:
            row.last_successful_check_at = last_successful_check_at
        if schema_fingerprint is not None:
            row.schema_fingerprint = schema_fingerprint
        row.updated_at = now
        self._flush()

    def update_asset_metadata(
        self,
        organization_id: str,
        asset_id: str,
        owner: str | None,
        tags: list[str] | None,
        description: str | None,
        now: datetime,
    ) -> DataAsset | None:
        row = self.session.scalar(
            select(DataAssetRow).where(
                DataAssetRow.organization_id == organization_id,
                DataAssetRow.id == asset_id,
            )
        )
        if row is None:
            return None
        row.owner = owner
        row.tags = list(tags or [])
        row.description = description
        row.updated_at = now
        self._flush()
        return _dto(DataAsset, row)

    def list_schema_snapshots(self, asset_id: str, limit: int) -> list[SchemaSnapshotRecord]:
        rows = self.session.scalars(
            select(AssetSchemaSnapshotRow)
            .where(AssetSchemaSnapshotRow.asset_id == asset_id)
            .order_by(AssetSchemaSnapshotRow.observed_at.desc(), AssetSchemaSnapshotRow.id.desc())
            .limit(limit)
        )
        return [_dto(SchemaSnapshotRecord, r) for r in rows]

    def save_asset_profile(
        self,
        profile: AssetProfileRecord,
        schema_snapshot: SchemaSnapshotRecord | None,
    ) -> None:
        self.session.add(
            AssetProfileRow(
                id=profile.id,
                organization_id=profile.organization_id,
                asset_id=profile.asset_id,
                run_id=profile.run_id,
                strategy=profile.strategy,
                is_exact=profile.is_exact,
                row_count=profile.row_count,
                column_count=profile.column_count,
                schema_fingerprint=profile.schema_fingerprint,
                profile_json=profile.profile_json,
                duration_ms=profile.duration_ms,
                created_at=profile.created_at,
            )
        )
        asset = self.session.get(DataAssetRow, profile.asset_id)
        if (
            asset is not None
            and schema_snapshot is not None
            and schema_snapshot.fingerprint != asset.schema_fingerprint
        ):
            self.session.add(
                AssetSchemaSnapshotRow(
                    id=schema_snapshot.id,
                    asset_id=profile.asset_id,
                    fingerprint=schema_snapshot.fingerprint,
                    schema_json=schema_snapshot.schema_json,
                    observed_at=schema_snapshot.observed_at,
                )
            )
            asset.schema_fingerprint = schema_snapshot.fingerprint
            asset.updated_at = profile.created_at
        self._flush()

    def get_latest_profile(self, asset_id: str) -> AssetProfileRecord | None:
        row = self.session.scalar(
            select(AssetProfileRow)
            .where(AssetProfileRow.asset_id == asset_id)
            .order_by(AssetProfileRow.created_at.desc(), AssetProfileRow.id.desc())
            .limit(1)
        )
        return _dto(AssetProfileRecord, row) if row else None

    def list_profiles(self, asset_id: str, limit: int) -> list[AssetProfileRecord]:
        rows = self.session.scalars(
            select(AssetProfileRow)
            .where(AssetProfileRow.asset_id == asset_id)
            .order_by(AssetProfileRow.created_at.desc(), AssetProfileRow.id.desc())
            .limit(limit)
        )
        return [_dto(AssetProfileRecord, r) for r in rows]

    # ---- contracts ----
    def _checks_for_version(self, version_id: str) -> list[CheckDef]:
        rows = self.session.scalars(
            select(CheckRow)
            .where(CheckRow.contract_version_id == version_id)
            .order_by(CheckRow.sort_order.asc())
        )
        return [_dto(CheckDef, r) for r in rows]

    def _version_dto(self, row: ContractVersionRow, *, with_checks: bool = True) -> ContractVersion:
        return _dto(
            ContractVersion, row, checks=self._checks_for_version(row.id) if with_checks else []
        )

    def _contract_dto(self, row: ContractRow, *, with_current: bool = True) -> Contract:
        current: ContractVersion | None = None
        if with_current and row.current_version > 0:
            version_row = self.session.scalar(
                select(ContractVersionRow).where(
                    ContractVersionRow.contract_id == row.id,
                    ContractVersionRow.version == row.current_version,
                )
            )
            if version_row is not None:
                current = self._version_dto(version_row)
        return _dto(Contract, row, current=current)

    def _insert_checks(self, version_id: str, checks: list[CheckDef]) -> None:
        for check in checks:
            self.session.add(
                CheckRow(
                    id=check.id,
                    contract_version_id=version_id,
                    check_key=check.check_key,
                    rule_type=check.rule_type,
                    config_json=check.config_json,
                    severity=check.severity,
                    enabled=check.enabled,
                    name=check.name,
                    owner=check.owner,
                    remediation=check.remediation,
                    description=check.description,
                    sort_order=check.sort_order,
                )
            )

    def create_contract(
        self,
        organization_id: str,
        asset_id: str,
        name: str,
        spec_json: dict[str, Any],
        checks: list[CheckDef],
        created_by: str | None,
        now: datetime,
    ) -> Contract:
        contract = ContractRow(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            asset_id=asset_id,
            name=name,
            status="ACTIVE",
            current_version=1,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        version = ContractVersionRow(
            id=str(uuid.uuid4()),
            contract_id=contract.id,
            version=1,
            spec_json=spec_json,
            created_by=created_by,
            created_at=now,
        )
        try:
            self.session.add(contract)
            self._flush()
            self.session.add(version)
            self._flush()
            self._insert_checks(version.id, checks)
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("A contract with this name already exists for this asset") from exc
        return self._contract_dto(contract)

    def add_contract_version(
        self,
        contract_id: str,
        spec_json: dict[str, Any],
        checks: list[CheckDef],
        created_by: str | None,
        now: datetime,
    ) -> ContractVersion:
        contract = self.session.get(ContractRow, contract_id)
        if contract is None:
            raise ConflictError("Contract no longer exists")
        next_version = contract.current_version + 1
        version = ContractVersionRow(
            id=str(uuid.uuid4()),
            contract_id=contract_id,
            version=next_version,
            spec_json=spec_json,
            created_by=created_by,
            created_at=now,
        )
        self.session.add(version)
        self._flush()
        self._insert_checks(version.id, checks)
        contract.current_version = next_version
        contract.updated_at = now
        self._flush()
        return self._version_dto(version)

    def get_contract(self, organization_id: str, contract_id: str) -> Contract | None:
        row = self.session.scalar(
            select(ContractRow).where(
                ContractRow.organization_id == organization_id, ContractRow.id == contract_id
            )
        )
        return self._contract_dto(row) if row else None

    def list_contracts(
        self,
        organization_id: str,
        *,
        asset_id: str | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> Page[Contract]:
        stmt = select(ContractRow).where(ContractRow.organization_id == organization_id)
        if asset_id:
            stmt = stmt.where(ContractRow.asset_id == asset_id)
        if status:
            stmt = stmt.where(ContractRow.status == status.upper())
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(ContractRow.created_at, ContractRow.id) < (_cursor_dt(created), row_id)
            )
        stmt = stmt.order_by(ContractRow.created_at.desc(), ContractRow.id.desc()).limit(limit + 1)
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = _enc_cursor(rows[-1].created_at.isoformat(), rows[-1].id)
        return Page(items=[self._contract_dto(r) for r in rows], next_cursor=next_cursor)

    def list_contract_versions(
        self, contract_id: str, limit: int, cursor: str | None
    ) -> Page[ContractVersion]:
        stmt = select(ContractVersionRow).where(ContractVersionRow.contract_id == contract_id)
        if cursor:
            version_s, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(ContractVersionRow.version, ContractVersionRow.id) < (int(version_s), row_id)
            )
        stmt = stmt.order_by(ContractVersionRow.version.desc()).limit(limit + 1)
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = _enc_cursor(str(rows[-1].version), rows[-1].id)
        return Page(
            items=[self._version_dto(r, with_checks=False) for r in rows], next_cursor=next_cursor
        )

    def get_contract_version_for_worker(self, version_id: str) -> ContractVersion | None:
        row = self.session.get(ContractVersionRow, version_id)
        return self._version_dto(row) if row else None

    def set_contract_status(self, contract_id: str, status: str, now: datetime) -> Contract | None:
        row = self.session.get(ContractRow, contract_id)
        if row is None:
            return None
        row.status = status
        row.updated_at = now
        self._flush()
        return self._contract_dto(row, with_current=False)

    def rename_contract(self, contract_id: str, name: str, now: datetime) -> Contract | None:
        row = self.session.get(ContractRow, contract_id)
        if row is None:
            return None
        row.name = name
        row.updated_at = now
        try:
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("A contract with this name already exists for this asset") from exc
        return self._contract_dto(row, with_current=False)

    def list_scheduled_contracts(self, limit: int, cursor: str | None) -> Page[Contract]:
        page_limit = max(1, min(int(limit), 500))
        stmt = (
            select(ContractRow)
            .where(ContractRow.status == "ACTIVE")
            .order_by(ContractRow.created_at.asc(), ContractRow.id.asc())
        )
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(ContractRow.created_at, ContractRow.id) > (_cursor_dt(created), row_id)
            )
        rows = list(self.session.scalars(stmt.limit(page_limit + 1)))
        next_cursor = None
        if len(rows) > page_limit:
            rows = rows[:page_limit]
            last = rows[-1]
            next_cursor = _enc_cursor(last.created_at.isoformat(), last.id)
        return Page(
            items=[self._contract_dto(r) for r in rows],
            next_cursor=next_cursor,
        )

    # ---- runs ----
    def create_run(self, run: Run, outbox_event_type: str = "run.requested") -> tuple[Run, bool]:
        if run.idempotency_key:
            existing = self.session.scalar(
                select(RunRow).where(RunRow.idempotency_key == run.idempotency_key)
            )
            if existing is not None:
                return _dto(Run, existing), False
        row = RunRow(
            id=run.id,
            organization_id=run.organization_id,
            asset_id=run.asset_id,
            contract_version_id=run.contract_version_id,
            kind=run.kind,
            trigger_type=run.trigger_type,
            status=run.status,
            idempotency_key=run.idempotency_key,
            attempt_count=run.attempt_count,
            max_attempts=run.max_attempts,
            cancel_requested=run.cancel_requested,
            queued_at=run.queued_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
            heartbeat_at=run.heartbeat_at,
            error_code=run.error_code,
            error_message=run.error_message,
            summary_json=run.summary_json,
            params_json=run.params_json,
            created_by=run.created_by,
            created_at=run.created_at,
        )
        event = OutboxEventRow(
            id=str(uuid.uuid4()),
            organization_id=run.organization_id,
            event_type=outbox_event_type,
            aggregate_id=run.id,
            payload_json={"run_id": run.id},
            traceparent=current_traceparent(),
            created_at=run.created_at,
        )
        self.session.add_all([row, event])
        try:
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            if run.idempotency_key:
                existing = self.session.scalar(
                    select(RunRow).where(RunRow.idempotency_key == run.idempotency_key)
                )
                if existing is not None:
                    return _dto(Run, existing), False
            raise ConflictError("Run could not be created due to a conflicting key") from exc
        return _dto(Run, row), True

    def save_ingested_validation_run(self, run: Run, results: list[CheckResult]) -> Run:
        """Persist an externally ingested (e.g. dbt) validation run without an outbox event."""
        row = RunRow(
            id=run.id,
            organization_id=run.organization_id,
            asset_id=run.asset_id,
            contract_version_id=run.contract_version_id,
            kind=run.kind,
            trigger_type=run.trigger_type,
            status=run.status,
            idempotency_key=run.idempotency_key,
            attempt_count=run.attempt_count,
            max_attempts=run.max_attempts,
            cancel_requested=run.cancel_requested,
            queued_at=run.queued_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
            heartbeat_at=run.heartbeat_at,
            error_code=run.error_code,
            error_message=run.error_message,
            summary_json=run.summary_json,
            params_json=run.params_json,
            created_by=run.created_by,
            created_at=run.created_at,
        )
        self.session.add(row)
        self._flush()
        self.save_check_results(run.id, results)
        self._flush()
        return _dto(Run, row)

    def get_run(self, organization_id: str, run_id: str) -> Run | None:
        row = self.session.scalar(
            select(RunRow).where(RunRow.organization_id == organization_id, RunRow.id == run_id)
        )
        return _dto(Run, row) if row else None

    def get_run_for_worker(self, run_id: str) -> Run | None:
        row = self.session.get(RunRow, run_id, populate_existing=True)
        return _dto(Run, row) if row else None

    def list_runs(
        self,
        organization_id: str,
        *,
        kind: str | None,
        status: str | None,
        asset_id: str | None,
        contract_version_id: str | None,
        limit: int,
        cursor: str | None,
    ) -> Page[Run]:
        stmt = select(RunRow).where(RunRow.organization_id == organization_id)
        if kind:
            stmt = stmt.where(RunRow.kind == kind.upper())
        if status:
            stmt = stmt.where(RunRow.status == status.upper())
        if asset_id:
            stmt = stmt.where(RunRow.asset_id == asset_id)
        if contract_version_id:
            stmt = stmt.where(RunRow.contract_version_id == contract_version_id)
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(tuple_(RunRow.created_at, RunRow.id) < (_cursor_dt(created), row_id))
        stmt = stmt.order_by(RunRow.created_at.desc(), RunRow.id.desc()).limit(limit + 1)
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = _enc_cursor(rows[-1].created_at.isoformat(), rows[-1].id)
        return Page(items=[_dto(Run, r) for r in rows], next_cursor=next_cursor)

    def claim_run(self, run_id: str, now: datetime) -> bool:
        result = self.session.execute(
            update(RunRow)
            .where(RunRow.id == run_id, RunRow.status == RunStatus.QUEUED.value)
            .values(
                status=RunStatus.RUNNING.value,
                started_at=now,
                heartbeat_at=now,
                finished_at=None,
                error_code=None,
                error_message=None,
            )
        )
        return bool(getattr(result, "rowcount", 0))

    def heartbeat_run(self, run_id: str, now: datetime) -> None:
        self.session.execute(
            update(RunRow)
            .where(RunRow.id == run_id, RunRow.status == RunStatus.RUNNING.value)
            .values(heartbeat_at=now)
        )

    def finish_run(
        self,
        run_id: str,
        status: str,
        summary_json: dict[str, Any],
        now: datetime,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> Run | None:
        terminal = [
            s.value
            for s in (
                RunStatus.SUCCEEDED,
                RunStatus.FAILED,
                RunStatus.CANCELLED,
                RunStatus.TIMED_OUT,
            )
        ]
        self.session.execute(
            update(RunRow)
            .where(RunRow.id == run_id, RunRow.status.notin_(terminal))
            .values(
                status=status,
                summary_json=summary_json,
                finished_at=now,
                heartbeat_at=now,
                error_code=error_code,
                error_message=error_message,
            )
        )
        row = self.session.get(RunRow, run_id, populate_existing=True)
        return _dto(Run, row) if row else None

    def requeue_run(
        self, run_id: str, error_code: str, error_message: str, now: datetime
    ) -> Run | None:
        self.session.execute(
            update(RunRow)
            .where(RunRow.id == run_id, RunRow.status == RunStatus.RUNNING.value)
            .values(
                status=RunStatus.QUEUED.value,
                attempt_count=RunRow.attempt_count + 1,
                started_at=None,
                finished_at=None,
                heartbeat_at=now,
                error_code=error_code,
                error_message=error_message,
            )
        )
        row = self.session.get(RunRow, run_id, populate_existing=True)
        return _dto(Run, row) if row else None

    def request_cancel(self, organization_id: str, run_id: str, now: datetime) -> Run | None:
        row = self.session.scalar(
            select(RunRow).where(RunRow.organization_id == organization_id, RunRow.id == run_id)
        )
        if row is None:
            return None
        if row.status == RunStatus.QUEUED.value:
            row.status = RunStatus.CANCELLED.value
            row.cancel_requested = True
            row.finished_at = now
            row.summary_json = {"cancel_requested": True}
            self._flush()
        elif row.status == RunStatus.RUNNING.value:
            row.cancel_requested = True
            self._flush()
        return _dto(Run, row)

    def save_check_results(self, run_id: str, results: list[CheckResult]) -> None:
        self.session.execute(delete(CheckResultRow).where(CheckResultRow.run_id == run_id))
        for result in results:
            self.session.add(
                CheckResultRow(
                    id=result.id,
                    run_id=run_id,
                    check_id=result.check_id,
                    check_key=result.check_key,
                    rule_type=result.rule_type,
                    name=result.name,
                    severity=result.severity,
                    status=result.status,
                    observed_json=result.observed_json,
                    expected_json=result.expected_json,
                    message=result.message,
                    duration_ms=result.duration_ms,
                    error_code=result.error_code,
                    created_at=result.created_at,
                )
            )
        self._flush()

    def list_check_results(self, run_id: str) -> list[CheckResult]:
        rows = self.session.scalars(
            select(CheckResultRow)
            .where(CheckResultRow.run_id == run_id)
            .order_by(CheckResultRow.created_at.asc(), CheckResultRow.id.asc())
        )
        return [_dto(CheckResult, r) for r in rows]

    def list_stuck_runs(self, cutoff: datetime, limit: int = 50) -> list[Run]:
        rows = self.session.scalars(
            select(RunRow)
            .where(
                RunRow.status == RunStatus.RUNNING.value,
                func.coalesce(RunRow.heartbeat_at, RunRow.started_at, RunRow.queued_at) < cutoff,
            )
            .order_by(RunRow.heartbeat_at.asc().nullsfirst())
            .limit(limit)
        )
        return [_dto(Run, r) for r in rows]

    # ---- metrics & baselines ----
    def add_metric_observation(self, observation: MetricObservation) -> None:
        self.session.add(
            MetricObservationRow(
                id=observation.id,
                organization_id=observation.organization_id,
                asset_id=observation.asset_id,
                metric_key=observation.metric_key,
                value_numeric=observation.value_numeric,
                value_json=observation.value_json,
                observed_at=observation.observed_at,
                run_id=observation.run_id,
                is_valid=observation.is_valid,
            )
        )

    def list_metric_observations(
        self,
        asset_id: str,
        metric_key: str,
        *,
        limit: int,
        before: datetime | None,
        valid_only: bool,
    ) -> list[MetricObservation]:
        stmt = select(MetricObservationRow).where(
            MetricObservationRow.asset_id == asset_id, MetricObservationRow.metric_key == metric_key
        )
        if before is not None:
            stmt = stmt.where(MetricObservationRow.observed_at < before)
        if valid_only:
            stmt = stmt.where(MetricObservationRow.is_valid.is_(True))
        stmt = stmt.order_by(
            MetricObservationRow.observed_at.desc(), MetricObservationRow.id.desc()
        ).limit(limit)
        rows = list(self.session.scalars(stmt))
        rows.reverse()
        return [_dto(MetricObservation, r) for r in rows]

    def upsert_baseline_model(
        self,
        asset_id: str,
        metric_key: str,
        strategy: str,
        config_json: dict[str, Any],
        snapshot_json: dict[str, Any],
        version: str,
        now: datetime,
    ) -> None:
        row = self.session.scalar(
            select(BaselineModelRow).where(
                BaselineModelRow.asset_id == asset_id, BaselineModelRow.metric_key == metric_key
            )
        )
        if row is None:
            self.session.add(
                BaselineModelRow(
                    id=str(uuid.uuid4()),
                    asset_id=asset_id,
                    metric_key=metric_key,
                    strategy=strategy,
                    config_json=config_json,
                    snapshot_json=snapshot_json,
                    version=version,
                    updated_at=now,
                )
            )
        else:
            row.strategy = strategy
            row.config_json = config_json
            row.snapshot_json = snapshot_json
            row.version = version
            row.updated_at = now

    def list_baseline_models(self, asset_id: str) -> list[BaselineModel]:
        rows = self.session.scalars(
            select(BaselineModelRow)
            .where(BaselineModelRow.asset_id == asset_id)
            .order_by(BaselineModelRow.metric_key.asc())
        )
        return [_dto(BaselineModel, r) for r in rows]

    # ---- incidents ----
    def find_unresolved_incident(self, asset_id: str, fingerprint: str) -> Incident | None:
        row = self.session.scalar(
            select(IncidentRow).where(
                IncidentRow.asset_id == asset_id,
                IncidentRow.fingerprint == fingerprint,
                IncidentRow.state.in_([IncidentState.OPEN.value, IncidentState.ACKNOWLEDGED.value]),
            )
        )
        return _dto(Incident, row) if row else None

    def create_incident(self, incident: Incident, event: IncidentEvent) -> Incident:
        row = IncidentRow(
            id=incident.id,
            organization_id=incident.organization_id,
            asset_id=incident.asset_id,
            check_id=incident.check_id,
            check_key=incident.check_key,
            fingerprint=incident.fingerprint,
            title=incident.title,
            severity=incident.severity,
            state=incident.state,
            first_seen_at=incident.first_seen_at,
            last_seen_at=incident.last_seen_at,
            resolved_at=incident.resolved_at,
            acknowledged_at=incident.acknowledged_at,
            acknowledged_by=incident.acknowledged_by,
            resolution_note=incident.resolution_note,
            current_run_id=incident.current_run_id,
            observed_json=incident.observed_json,
            expected_json=incident.expected_json,
            explanation=incident.explanation,
            event_count=incident.event_count,
            created_at=incident.created_at,
            updated_at=incident.updated_at,
        )
        self.session.add(row)
        self._flush()
        self.add_incident_event(event)
        self._flush()
        return _dto(Incident, row)

    def add_incident_event(self, event: IncidentEvent) -> None:
        self.session.add(
            IncidentEventRow(
                id=event.id,
                incident_id=event.incident_id,
                event_type=event.event_type,
                actor_id=event.actor_id,
                payload_safe_json=event.payload_safe_json,
                created_at=event.created_at,
            )
        )

    def update_incident_recurrence(
        self,
        incident_id: str,
        run_id: str,
        observed_json: dict[str, Any],
        expected_json: dict[str, Any],
        explanation: str | None,
        severity: str,
        now: datetime,
    ) -> Incident | None:
        row = self.session.get(IncidentRow, incident_id)
        if row is None:
            return None
        row.last_seen_at = now
        row.current_run_id = run_id
        row.observed_json = observed_json
        row.expected_json = expected_json
        row.explanation = explanation
        row.severity = severity
        row.event_count = row.event_count + 1
        row.updated_at = now
        self._flush()
        return _dto(Incident, row)

    def update_incident_state(
        self,
        incident_id: str,
        state: str,
        now: datetime,
        *,
        resolution_note: str | None = None,
        resolved_at: datetime | None = None,
        acknowledged_at: datetime | None = None,
        acknowledged_by: str | None = None,
    ) -> Incident | None:
        row = self.session.get(IncidentRow, incident_id)
        if row is None:
            return None
        row.state = state
        row.updated_at = now
        if resolution_note is not None:
            row.resolution_note = resolution_note
        if resolved_at is not None:
            row.resolved_at = resolved_at
        if acknowledged_at is not None:
            row.acknowledged_at = acknowledged_at
        if acknowledged_by is not None:
            row.acknowledged_by = acknowledged_by
        self._flush()
        return _dto(Incident, row)

    def list_incidents(
        self,
        organization_id: str,
        *,
        state: str | None,
        severity: str | None,
        asset_id: str | None,
        q: str | None,
        limit: int,
        cursor: str | None,
    ) -> Page[Incident]:
        stmt = select(IncidentRow).where(IncidentRow.organization_id == organization_id)
        if state:
            stmt = stmt.where(IncidentRow.state == state)
        if severity:
            stmt = stmt.where(IncidentRow.severity == severity)
        if asset_id:
            stmt = stmt.where(IncidentRow.asset_id == asset_id)
        if q:
            pattern = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(IncidentRow.title).like(pattern),
                    func.lower(IncidentRow.check_key).like(pattern),
                )
            )
        if cursor:
            last_seen, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(IncidentRow.last_seen_at, IncidentRow.id) < (_cursor_dt(last_seen), row_id)
            )
        stmt = stmt.order_by(IncidentRow.last_seen_at.desc(), IncidentRow.id.desc()).limit(
            limit + 1
        )
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = _enc_cursor(rows[-1].last_seen_at.isoformat(), rows[-1].id)
        return Page(items=[_dto(Incident, r) for r in rows], next_cursor=next_cursor)

    def get_incident(self, organization_id: str, incident_id: str) -> Incident | None:
        row = self.session.scalar(
            select(IncidentRow).where(
                IncidentRow.organization_id == organization_id, IncidentRow.id == incident_id
            )
        )
        return _dto(Incident, row) if row else None

    def get_incident_for_worker(self, incident_id: str) -> Incident | None:
        row = self.session.get(IncidentRow, incident_id)
        return _dto(Incident, row) if row else None

    def list_incident_events(self, incident_id: str, limit: int = 200) -> list[IncidentEvent]:
        rows = self.session.scalars(
            select(IncidentEventRow)
            .where(IncidentEventRow.incident_id == incident_id)
            .order_by(IncidentEventRow.created_at.asc(), IncidentEventRow.id.asc())
            .limit(limit)
        )
        return [_dto(IncidentEvent, r) for r in rows]

    def list_unresolved_incidents_for_asset(self, asset_id: str) -> list[Incident]:
        rows = self.session.scalars(
            select(IncidentRow).where(
                IncidentRow.asset_id == asset_id,
                IncidentRow.state.in_([IncidentState.OPEN.value, IncidentState.ACKNOWLEDGED.value]),
            )
        )
        return [_dto(Incident, r) for r in rows]

    # ---- notifications ----
    def create_channel(
        self,
        organization_id: str,
        name: str,
        channel_type: str,
        config_safe_json: dict[str, Any],
        secret_encrypted: str | None,
        enabled: bool,
        now: datetime,
    ) -> NotificationChannel:
        row = NotificationChannelRow(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            name=name,
            type=channel_type,
            config_safe_json=config_safe_json,
            secret_encrypted=secret_encrypted,
            enabled=enabled,
            version=1,
            consecutive_failures=0,
            circuit_open_until=None,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        try:
            self._flush()
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("A notification channel with this name already exists") from exc
        return _dto(NotificationChannel, row)

    def list_channels(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[NotificationChannel]:
        stmt = select(NotificationChannelRow).where(
            NotificationChannelRow.organization_id == organization_id
        )
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(NotificationChannelRow.created_at, NotificationChannelRow.id)
                < (_cursor_dt(created), row_id)
            )
        stmt = stmt.order_by(
            NotificationChannelRow.created_at.desc(), NotificationChannelRow.id.desc()
        ).limit(limit + 1)
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = _enc_cursor(rows[-1].created_at.isoformat(), rows[-1].id)
        return Page(items=[_dto(NotificationChannel, r) for r in rows], next_cursor=next_cursor)

    def get_channel(self, organization_id: str, channel_id: str) -> NotificationChannel | None:
        row = self.session.scalar(
            select(NotificationChannelRow).where(
                NotificationChannelRow.organization_id == organization_id,
                NotificationChannelRow.id == channel_id,
            )
        )
        return _dto(NotificationChannel, row) if row else None

    def update_channel(
        self,
        organization_id: str,
        channel_id: str,
        *,
        expected_version: int,
        name: str,
        config_safe_json: dict[str, Any],
        secret_encrypted: str | None,
        enabled: bool,
        now: datetime,
    ) -> NotificationChannel | None:
        try:
            result = self.session.execute(
                update(NotificationChannelRow)
                .where(
                    NotificationChannelRow.organization_id == organization_id,
                    NotificationChannelRow.id == channel_id,
                    NotificationChannelRow.version == expected_version,
                )
                .values(
                    name=name,
                    config_safe_json=config_safe_json,
                    secret_encrypted=secret_encrypted,
                    enabled=enabled,
                    updated_at=now,
                    version=NotificationChannelRow.version + 1,
                )
                .execution_options(synchronize_session=False)
            )
        except IntegrityError as exc:
            self.rollback()
            raise ConflictError("A notification channel with this name already exists") from exc
        if not getattr(result, "rowcount", 0):
            exists = self.session.scalar(
                select(NotificationChannelRow.id).where(
                    NotificationChannelRow.organization_id == organization_id,
                    NotificationChannelRow.id == channel_id,
                )
            )
            if exists is not None:
                raise ConflictError(
                    "Notification channel was modified concurrently; refresh and retry"
                )
            return None
        row = self.session.scalar(
            select(NotificationChannelRow)
            .where(
                NotificationChannelRow.organization_id == organization_id,
                NotificationChannelRow.id == channel_id,
            )
            .execution_options(populate_existing=True)
        )
        return _dto(NotificationChannel, row) if row is not None else None

    def delete_channel(self, organization_id: str, channel_id: str) -> bool:
        result = self.session.execute(
            delete(NotificationChannelRow).where(
                NotificationChannelRow.organization_id == organization_id,
                NotificationChannelRow.id == channel_id,
            )
        )
        return bool(getattr(result, "rowcount", 0))

    def list_enabled_channels(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[NotificationChannel]:
        page_limit = max(1, min(int(limit), 500))
        stmt = (
            select(NotificationChannelRow)
            .where(
                NotificationChannelRow.organization_id == organization_id,
                NotificationChannelRow.enabled.is_(True),
            )
            .order_by(NotificationChannelRow.created_at.asc(), NotificationChannelRow.id.asc())
        )
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(NotificationChannelRow.created_at, NotificationChannelRow.id)
                > (_cursor_dt(created), row_id)
            )
        rows = list(self.session.scalars(stmt.limit(page_limit + 1)))
        next_cursor = None
        if len(rows) > page_limit:
            rows = rows[:page_limit]
            last = rows[-1]
            next_cursor = _enc_cursor(last.created_at.isoformat(), last.id)
        return Page(items=[_dto(NotificationChannel, r) for r in rows], next_cursor=next_cursor)

    def list_enabled_channels_by_type(
        self, channel_type: str, limit: int, cursor: str | None
    ) -> Page[NotificationChannel]:
        page_limit = max(1, min(int(limit), 500))
        stmt = (
            select(NotificationChannelRow)
            .where(
                NotificationChannelRow.type == channel_type,
                NotificationChannelRow.enabled.is_(True),
            )
            .order_by(NotificationChannelRow.created_at.asc(), NotificationChannelRow.id.asc())
        )
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(NotificationChannelRow.created_at, NotificationChannelRow.id)
                > (_cursor_dt(created), row_id)
            )
        rows = list(self.session.scalars(stmt.limit(page_limit + 1)))
        next_cursor = None
        if len(rows) > page_limit:
            rows = rows[:page_limit]
            last = rows[-1]
            next_cursor = _enc_cursor(last.created_at.isoformat(), last.id)
        return Page(items=[_dto(NotificationChannel, r) for r in rows], next_cursor=next_cursor)

    def record_channel_delivery_success(self, channel_id: str) -> None:
        self.session.execute(
            update(NotificationChannelRow)
            .where(NotificationChannelRow.id == channel_id)
            .values(consecutive_failures=0, circuit_open_until=None)
        )

    def record_channel_delivery_failure(
        self, channel_id: str, now: datetime, *, threshold: int, cooldown_seconds: int
    ) -> bool:
        """Increment the channel failure counter; open the breaker at threshold.

        Returns True when the channel is now in the open state. A row whose
        ``circuit_open_until`` is in the past with failures >= threshold acts as
        half-open: the next delivery is allowed and success resets the counter.
        """
        new_failures = NotificationChannelRow.consecutive_failures + 1
        self.session.execute(
            update(NotificationChannelRow)
            .where(NotificationChannelRow.id == channel_id)
            .values(
                consecutive_failures=new_failures,
                circuit_open_until=case(
                    (
                        new_failures >= threshold,
                        now + timedelta(seconds=cooldown_seconds),
                    ),
                    else_=NotificationChannelRow.circuit_open_until,
                ),
            )
            .execution_options(synchronize_session=False)
        )
        row = self.session.get(NotificationChannelRow, channel_id, populate_existing=True)
        return bool(
            row is not None
            and row.consecutive_failures >= threshold
            and row.circuit_open_until is not None
            and row.circuit_open_until > now
        )

    def ensure_delivery(
        self, incident_id: str, channel_id: str, event_type: str, now: datetime
    ) -> bool:
        existing = self.session.scalar(
            select(NotificationDeliveryRow.id).where(
                NotificationDeliveryRow.incident_id == incident_id,
                NotificationDeliveryRow.channel_id == channel_id,
                NotificationDeliveryRow.event_type == event_type,
            )
        )
        if existing is not None:
            return False
        incident = self.session.get(IncidentRow, incident_id)
        delivery = NotificationDeliveryRow(
            id=str(uuid.uuid4()),
            organization_id=incident.organization_id if incident else "",
            incident_id=incident_id,
            channel_id=channel_id,
            event_type=event_type,
            status="PENDING",
            attempt_count=0,
            created_at=now,
        )
        self.session.add(delivery)
        self.session.add(
            OutboxEventRow(
                id=str(uuid.uuid4()),
                organization_id=incident.organization_id if incident else None,
                event_type="notification.deliver",
                aggregate_id=delivery.id,
                payload_json={"delivery_id": delivery.id},
                traceparent=current_traceparent(),
                created_at=now,
            )
        )
        return True

    def list_deliveries(self, organization_id: str, limit: int) -> list[NotificationDelivery]:
        rows = self.session.scalars(
            select(NotificationDeliveryRow)
            .where(NotificationDeliveryRow.organization_id == organization_id)
            .order_by(NotificationDeliveryRow.created_at.desc(), NotificationDeliveryRow.id.desc())
            .limit(limit)
        )
        return [_dto(NotificationDelivery, r) for r in rows]

    def get_delivery_for_organization(
        self, organization_id: str, delivery_id: str
    ) -> NotificationDelivery | None:
        row = self.session.scalar(
            select(NotificationDeliveryRow).where(
                NotificationDeliveryRow.organization_id == organization_id,
                NotificationDeliveryRow.id == delivery_id,
            )
        )
        return _dto(NotificationDelivery, row) if row else None

    def reset_failed_delivery_for_retry(
        self, organization_id: str, delivery_id: str
    ) -> NotificationDelivery | None:
        row = self.session.scalar(
            select(NotificationDeliveryRow).where(
                NotificationDeliveryRow.organization_id == organization_id,
                NotificationDeliveryRow.id == delivery_id,
            )
        )
        if row is None or row.status != "FAILED":
            return None
        row.status = "PENDING"
        row.attempt_count = 0
        row.last_error = None
        row.sent_at = None
        self._flush()
        return _dto(NotificationDelivery, row)

    def get_delivery_for_worker(self, delivery_id: str) -> NotificationDelivery | None:
        row = self.session.get(NotificationDeliveryRow, delivery_id)
        return _dto(NotificationDelivery, row) if row else None

    def get_delivery_context(
        self, delivery_id: str
    ) -> tuple[NotificationDelivery, Incident, NotificationChannel, DataAsset] | None:
        result = self.session.execute(
            select(NotificationDeliveryRow, IncidentRow, NotificationChannelRow, DataAssetRow)
            .join(IncidentRow, IncidentRow.id == NotificationDeliveryRow.incident_id)
            .join(
                NotificationChannelRow,
                NotificationChannelRow.id == NotificationDeliveryRow.channel_id,
            )
            .join(DataAssetRow, DataAssetRow.id == IncidentRow.asset_id)
            .where(NotificationDeliveryRow.id == delivery_id)
        ).first()
        if result is None:
            return None
        d, i, c, a = result
        return (
            _dto(NotificationDelivery, d),
            _dto(Incident, i),
            _dto(NotificationChannel, c),
            _dto(DataAsset, a),
        )

    def mark_delivery_result(
        self,
        delivery_id: str,
        status: str,
        attempt_count: int,
        last_error: str | None,
        sent_at: datetime | None,
        now: datetime,
    ) -> None:
        self.session.execute(
            update(NotificationDeliveryRow)
            .where(NotificationDeliveryRow.id == delivery_id)
            .values(
                status=status, attempt_count=attempt_count, last_error=last_error, sent_at=sent_at
            )
        )

    # ---- lineage ----
    def upsert_lineage_node(
        self,
        organization_id: str,
        namespace: str,
        name: str,
        node_type: str,
        asset_id: str | None,
        now: datetime,
    ) -> LineageNode:
        row = self._ensure_lineage_node(organization_id, namespace, name, node_type, asset_id, now)
        return _dto(LineageNode, row)

    def upsert_lineage_edge(
        self,
        organization_id: str,
        upstream_node_id: str,
        downstream_node_id: str,
        run_id: str | None,
        observed_at: datetime,
        now: datetime,
    ) -> LineageEdge:
        row = self.session.scalar(
            select(LineageEdgeRow).where(
                LineageEdgeRow.upstream_node_id == upstream_node_id,
                LineageEdgeRow.downstream_node_id == downstream_node_id,
            )
        )
        if row is None:
            row = LineageEdgeRow(
                id=str(uuid.uuid4()),
                organization_id=organization_id,
                upstream_node_id=upstream_node_id,
                downstream_node_id=downstream_node_id,
                last_run_id=run_id,
                observed_at=observed_at,
                created_at=now,
            )
            self.session.add(row)
        else:
            if run_id is not None:
                row.last_run_id = run_id
            row.observed_at = observed_at
        self._flush()
        return _dto(LineageEdge, row)

    def get_lineage_graph(
        self,
        organization_id: str,
        *,
        node_limit: int,
        edge_limit: int,
    ) -> tuple[list[LineageNode], list[LineageEdge], bool]:
        node_cap = max(1, min(int(node_limit), 5000))
        edge_cap = max(1, min(int(edge_limit), 10000))
        node_rows = list(
            self.session.scalars(
                select(LineageNodeRow)
                .where(LineageNodeRow.organization_id == organization_id)
                .order_by(LineageNodeRow.name.asc(), LineageNodeRow.id.asc())
                .limit(node_cap + 1)
            )
        )
        edge_rows = list(
            self.session.scalars(
                select(LineageEdgeRow)
                .where(LineageEdgeRow.organization_id == organization_id)
                .order_by(LineageEdgeRow.created_at.asc(), LineageEdgeRow.id.asc())
                .limit(edge_cap + 1)
            )
        )
        node_truncated = len(node_rows) > node_cap
        edge_truncated = len(edge_rows) > edge_cap
        return (
            [_dto(LineageNode, n) for n in node_rows[:node_cap]],
            [_dto(LineageEdge, e) for e in edge_rows[:edge_cap]],
            node_truncated or edge_truncated,
        )

    def get_lineage_node_for_asset(self, asset_id: str) -> LineageNode | None:
        row = self.session.scalar(
            select(LineageNodeRow)
            .where(LineageNodeRow.asset_id == asset_id)
            .order_by(LineageNodeRow.created_at.asc())
            .limit(1)
        )
        return _dto(LineageNode, row) if row else None

    # ---- audit & outbox ----
    def add_audit_event(self, event: AuditEvent) -> None:
        self.session.add(
            AuditEventRow(
                id=event.id,
                organization_id=event.organization_id,
                actor_id=event.actor_id,
                action=event.action,
                target_type=event.target_type,
                target_id=event.target_id,
                metadata_safe_json=event.metadata_safe_json,
                created_at=event.created_at,
            )
        )

    def list_audit_events(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[AuditEvent]:
        stmt = select(AuditEventRow).where(AuditEventRow.organization_id == organization_id)
        if cursor:
            created, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(AuditEventRow.created_at, AuditEventRow.id) < (_cursor_dt(created), row_id)
            )
        stmt = stmt.order_by(AuditEventRow.created_at.desc(), AuditEventRow.id.desc()).limit(
            limit + 1
        )
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            next_cursor = _enc_cursor(rows[-1].created_at.isoformat(), rows[-1].id)
        return Page(items=[_dto(AuditEvent, r) for r in rows], next_cursor=next_cursor)

    def add_outbox_event(
        self,
        organization_id: str | None,
        event_type: str,
        aggregate_id: str,
        payload_json: dict[str, Any],
        now: datetime,
    ) -> OutboxEvent:
        row = OutboxEventRow(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            event_type=event_type,
            aggregate_id=aggregate_id,
            payload_json=payload_json,
            traceparent=current_traceparent(),
            created_at=now,
        )
        self.session.add(row)
        self._flush()
        return _dto(OutboxEvent, row)

    def list_unpublished_outbox(self, limit: int) -> list[OutboxEvent]:
        rows = self.session.scalars(
            select(OutboxEventRow)
            .where(
                OutboxEventRow.published_at.is_(None),
                OutboxEventRow.dead_lettered_at.is_(None),
            )
            .order_by(OutboxEventRow.created_at.asc(), OutboxEventRow.id.asc())
            .limit(limit)
        )
        return [_dto(OutboxEvent, r) for r in rows]

    def list_dead_lettered_outbox(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[OutboxEvent]:
        stmt = select(OutboxEventRow).where(
            OutboxEventRow.organization_id == organization_id,
            OutboxEventRow.dead_lettered_at.is_not(None),
        )
        if cursor:
            dead_at, row_id = _dec_cursor(cursor)
            stmt = stmt.where(
                tuple_(OutboxEventRow.dead_lettered_at, OutboxEventRow.id)
                < (_cursor_dt(dead_at), row_id)
            )
        stmt = stmt.order_by(
            OutboxEventRow.dead_lettered_at.desc(), OutboxEventRow.id.desc()
        ).limit(limit + 1)
        rows = list(self.session.scalars(stmt))
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            if last.dead_lettered_at is not None:
                next_cursor = _enc_cursor(last.dead_lettered_at.isoformat(), last.id)
        return Page(items=[_dto(OutboxEvent, r) for r in rows], next_cursor=next_cursor)

    def get_dead_letter_for_organization(
        self, organization_id: str, event_id: str
    ) -> OutboxEvent | None:
        row = self.session.scalar(
            select(OutboxEventRow).where(
                OutboxEventRow.organization_id == organization_id,
                OutboxEventRow.id == event_id,
                OutboxEventRow.dead_lettered_at.is_not(None),
            )
        )
        return _dto(OutboxEvent, row) if row else None

    def replay_dead_lettered_outbox(
        self, organization_id: str, event_id: str
    ) -> OutboxEvent | None:
        row = self.session.scalar(
            select(OutboxEventRow).where(
                OutboxEventRow.organization_id == organization_id,
                OutboxEventRow.id == event_id,
                OutboxEventRow.dead_lettered_at.is_not(None),
            )
        )
        if row is None:
            return None
        row.dead_lettered_at = None
        row.attempts = 0
        row.last_error = None
        row.published_at = None
        self._flush()
        return _dto(OutboxEvent, row)

    def count_dead_lettered_outbox(self) -> int:
        return int(
            self.session.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(OutboxEventRow.dead_lettered_at.is_not(None))
            )
            or 0
        )

    def mark_outbox_published(self, event_id: str, now: datetime) -> None:
        self.session.execute(
            update(OutboxEventRow).where(OutboxEventRow.id == event_id).values(published_at=now)
        )

    def mark_outbox_attempt_failed(
        self, event_id: str, error: str, *, max_attempts: int, now: datetime
    ) -> bool:
        row = self.session.get(OutboxEventRow, event_id)
        if row is None:
            return False
        row.attempts += 1
        row.last_error = error[:300]
        if row.attempts >= max_attempts and row.dead_lettered_at is None:
            row.dead_lettered_at = now
            self._flush()
            return True
        self._flush()
        return False

    # ---- overview statistics ----
    def count_assets_by_health(self, organization_id: str) -> dict[str, int]:
        rows = self.session.execute(
            select(DataAssetRow.health_status, func.count())
            .where(DataAssetRow.organization_id == organization_id)
            .group_by(DataAssetRow.health_status)
        ).all()
        return {str(status): int(count) for status, count in rows}

    def count_incidents_by_state_and_severity(self, organization_id: str) -> dict[str, Any]:
        rows = self.session.execute(
            select(IncidentRow.state, IncidentRow.severity, func.count())
            .where(
                IncidentRow.organization_id == organization_id,
                IncidentRow.state.in_([IncidentState.OPEN.value, IncidentState.ACKNOWLEDGED.value]),
            )
            .group_by(IncidentRow.state, IncidentRow.severity)
        ).all()
        open_by: dict[str, int] = {}
        ack_by: dict[str, int] = {}
        for state, severity, count in rows:
            if state == IncidentState.OPEN.value:
                open_by[str(severity)] = int(count)
            else:
                ack_by[str(severity)] = int(count)
        since = _now() - timedelta(days=7)
        resolved_7d = int(
            self.session.scalar(
                select(func.count())
                .select_from(IncidentRow)
                .where(
                    IncidentRow.organization_id == organization_id,
                    IncidentRow.state == IncidentState.RESOLVED.value,
                    IncidentRow.resolved_at >= since,
                )
            )
            or 0
        )
        return {
            "open_by_severity": open_by,
            "acknowledged_by_severity": ack_by,
            "open_total": sum(open_by.values()),
            "acknowledged_total": sum(ack_by.values()),
            "resolved_7d": resolved_7d,
        }

    def check_outcomes_timeline(self, organization_id: str, days: int) -> list[dict[str, Any]]:
        days = max(1, min(days, 90))
        now = _now()
        start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
        day_expr = func.date_trunc("day", CheckResultRow.created_at)
        rows = self.session.execute(
            select(day_expr, CheckResultRow.status, func.count())
            .join(RunRow, RunRow.id == CheckResultRow.run_id)
            .where(RunRow.organization_id == organization_id, CheckResultRow.created_at >= start)
            .group_by(day_expr, CheckResultRow.status)
        ).all()
        buckets: dict[str, dict[str, int]] = {}
        for day_value, status, count in rows:
            key = day_value.astimezone(UTC).date().isoformat()
            bucket = buckets.setdefault(key, {"passed": 0, "failed": 0, "errors": 0, "skipped": 0})
            s = str(status).lower()
            if s == "passed":
                bucket["passed"] += int(count)
            elif s == "failed":
                bucket["failed"] += int(count)
            elif s == "error":
                bucket["errors"] += int(count)
            else:
                bucket["skipped"] += int(count)
        result: list[dict[str, Any]] = []
        for offset in range(days):
            key = (start + timedelta(days=offset)).date().isoformat()
            bucket = buckets.get(key, {"passed": 0, "failed": 0, "errors": 0, "skipped": 0})
            result.append({"date": key, **bucket})
        return result

    def list_stale_assets(
        self, organization_id: str, older_than: datetime, limit: int
    ) -> list[DataAsset]:
        rows = self.session.scalars(
            select(DataAssetRow)
            .where(
                DataAssetRow.organization_id == organization_id,
                or_(
                    DataAssetRow.last_successful_check_at.is_(None),
                    DataAssetRow.last_successful_check_at < older_than,
                ),
            )
            .order_by(
                DataAssetRow.last_successful_check_at.asc().nullsfirst(),
                DataAssetRow.qualified_name.asc(),
            )
            .limit(limit)
        )
        return [_dto(DataAsset, r) for r in rows]

    def count_sources(self, organization_id: str) -> int:
        return int(
            self.session.scalar(
                select(func.count())
                .select_from(DataSourceRow)
                .where(DataSourceRow.organization_id == organization_id)
            )
            or 0
        )

    def count_contracts(self, organization_id: str, status: str | None = None) -> int:
        stmt = (
            select(func.count())
            .select_from(ContractRow)
            .where(ContractRow.organization_id == organization_id)
        )
        if status:
            stmt = stmt.where(ContractRow.status == status.upper())
        return int(self.session.scalar(stmt) or 0)

    def list_checks_due_summary(self, organization_id: str) -> dict[str, int]:
        active = self.count_contracts(organization_id, "ACTIVE")
        return {"active_contracts": active}
