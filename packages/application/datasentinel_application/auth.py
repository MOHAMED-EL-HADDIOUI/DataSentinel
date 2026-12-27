from __future__ import annotations

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog
from datasentinel_domain.credentials import (
    generate_api_key,
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)
from datasentinel_domain.enums import Permission, Role, role_has_permission
from datasentinel_domain.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RuleError,
)

from datasentinel_application.access import has_permission
from datasentinel_application.models import (
    ApiKey,
    AuditEvent,
    Invitation,
    Membership,
    Organization,
    Page,
    Principal,
    SessionRecord,
    User,
)
from datasentinel_application.outbound import OutboundEmailError, OutboundEmailSender
from datasentinel_application.ports import Repository
from datasentinel_application.settings import Settings
from datasentinel_application.transactions import transactional_service

ROLE_RANK: dict[str, int] = {
    Role.OWNER.value: 5,
    Role.ADMIN.value: 4,
    Role.DATA_ENGINEER.value: 3,
    Role.ANALYST.value: 2,
    Role.VIEWER.value: 1,
}

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
# Precomputed valid hash used to equalize timing when an email does not exist.
_DUMMY_HASH = hash_password("datasentinel-dummy-password")


def _now() -> datetime:
    return datetime.now(UTC)


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return slug[:48] or "workspace"


def _validate_email(email: str) -> str:
    email = email.strip().lower()
    if len(email) > 254 or not _EMAIL_RE.match(email):
        raise RuleError("A valid email address is required")
    return email


def _validate_role(role: str) -> str:
    try:
        return Role(role).value
    except ValueError as exc:
        raise RuleError(f"Unknown role '{role}'") from exc


@dataclass
class AuthResult:
    user: User
    organization: Organization
    membership: Membership
    session: SessionRecord
    session_token: str
    csrf_token: str


log = structlog.get_logger("datasentinel.auth")

MAX_INVITATION_DAYS = 30


@transactional_service
class AuthService:
    def __init__(
        self,
        repo: Repository,
        session_ttl_hours: int = 24,
        settings: Settings | None = None,
        *,
        email_sender: OutboundEmailSender,
    ) -> None:
        self.repo = repo
        self.session_ttl_hours = session_ttl_hours
        self.settings = settings
        self.email_sender = email_sender

    # ---- bootstrap / login ----
    def bootstrap_status(self) -> bool:
        """True when at least one user exists (setup is complete)."""
        return self.repo.count_users() > 0

    def bootstrap(self, org_name: str, email: str, display_name: str, password: str) -> AuthResult:
        if self.repo.count_users() > 0:
            raise ConflictError("DataSentinel is already bootstrapped; sign in instead")
        org_name = org_name.strip()
        display_name = display_name.strip()
        if not org_name or len(org_name) > 120:
            raise RuleError("Organization name is required and must be at most 120 characters")
        if not display_name or len(display_name) > 120:
            raise RuleError("Display name is required and must be at most 120 characters")
        email = _validate_email(email)
        try:
            password_hash = hash_password(password)
        except ValueError as exc:
            raise RuleError(str(exc)) from exc
        now = _now()
        slug = slugify(org_name)
        if self.repo.get_organization_by_slug(slug) is not None:
            slug = f"{slug}-{secrets.token_hex(2)}"
        org, user, membership = self.repo.create_organization_with_owner(
            org_name, slug, email, display_name, password_hash, now
        )
        self._audit(
            org.id, user.id, "organization.created", "organization", org.id, {"name": org.name}
        )
        self._audit(org.id, user.id, "auth.bootstrap", "user", user.id, {})
        result = self._issue_session(user, org, membership, now)
        self.repo.commit()
        return result

    def login(
        self, email: str, password: str, organization_slug: str | None = None
    ) -> AuthResult | None:
        email = email.strip().lower()
        user = self.repo.get_user_by_email(email)
        if user is None:
            verify_password(password, _DUMMY_HASH)
            return None
        if not verify_password(password, user.password_hash):
            return None
        if user.status != "ACTIVE":
            return None
        memberships = self.repo.list_memberships_for_user(user.id)
        if not memberships:
            return None
        membership: Membership | None = None
        org: Organization | None = None
        if organization_slug:
            for m, o in memberships:
                if o.slug == organization_slug:
                    membership, org = m, o
                    break
        else:
            membership, org = memberships[0]
        if membership is None or org is None:
            return None
        now = _now()
        result = self._issue_session(user, org, membership, now)
        self.repo.commit()
        return result

    def _issue_session(
        self, user: User, org: Organization, membership: Membership, now: datetime
    ) -> AuthResult:
        token = generate_session_token()
        csrf_token = secrets.token_urlsafe(24)
        expires_at = now + timedelta(hours=self.session_ttl_hours)
        session = self.repo.create_session(
            user.id, org.id, hash_session_token(token), expires_at, now
        )
        return AuthResult(
            user=user,
            organization=org,
            membership=membership,
            session=session,
            session_token=token,
            csrf_token=csrf_token,
        )

    def logout(self, token: str) -> None:
        self.repo.revoke_session(hash_session_token(token), _now())
        self.repo.commit()

    def change_password(
        self, principal: Principal, current_password: str, new_password: str
    ) -> int:
        if principal.auth_type != "session" or not principal.session_id:
            raise PermissionDeniedError("A browser session is required to change the password")
        user = self.repo.get_user(principal.user_id)
        if user is None or user.status != "ACTIVE":
            raise NotFoundError("User not found")
        if not verify_password(current_password, user.password_hash):
            raise RuleError("Current password is incorrect")
        if new_password == current_password:
            raise RuleError("New password must differ from the current password")
        try:
            password_hash = hash_password(new_password)
        except ValueError as exc:
            raise RuleError(str(exc)) from exc
        now = _now()
        self.repo.update_user_password(user.id, password_hash, now)
        revoked = self.repo.revoke_other_sessions(user.id, principal.session_id, now)
        self._audit(
            principal.organization_id,
            principal.user_id,
            "auth.password_changed",
            "user",
            user.id,
            {"revoked_sessions": revoked},
        )
        self.repo.commit()
        return revoked

    def update_profile(self, principal: Principal, display_name: str) -> User:
        if principal.auth_type != "session":
            raise PermissionDeniedError("A browser session is required to update your profile")
        user = self.repo.get_user(principal.user_id)
        if user is None or user.status != "ACTIVE":
            raise NotFoundError("User not found")
        display_name = display_name.strip()
        if not display_name or len(display_name) > 120:
            raise RuleError("Display name is required and must be at most 120 characters")
        if display_name == user.display_name:
            return user
        updated = self.repo.update_user_display_name(user.id, display_name, _now())
        if updated is None:
            raise NotFoundError("User not found")
        self._audit(
            principal.organization_id,
            principal.user_id,
            "auth.profile_updated",
            "user",
            user.id,
            {"display_name": display_name},
        )
        self.repo.commit()
        return updated

    # ---- request authentication ----
    def authenticate_session(self, token: str) -> Principal | None:
        if not token:
            return None
        token_hash = hash_session_token(token)
        row = self.repo.get_session_principal(token_hash, _now())
        if row is None:
            return None
        session, user, org, membership = row
        return Principal(
            organization_id=org.id,
            organization_slug=org.slug,
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=membership.role,
            auth_type="session",
            session_id=session.id,
            session_token_hash=token_hash,
        )

    def authenticate_api_key(self, secret: str) -> Principal | None:
        if not secret.startswith("ds_") or len(secret) < 12:
            return None
        prefix = secret[:12]
        key = self.repo.get_api_key_by_prefix(prefix)
        if key is None:
            return None
        import hmac

        from datasentinel_domain.credentials import hash_api_key

        if not hmac.compare_digest(key.key_hash, hash_api_key(secret)):
            return None
        now = _now()
        if key.revoked_at is not None or (key.expires_at is not None and key.expires_at <= now):
            return None
        org = self.repo.get_organization(key.organization_id)
        if org is None:
            return None
        self.repo.touch_api_key(key.id, now)
        self.repo.commit()
        return Principal(
            organization_id=org.id,
            organization_slug=org.slug,
            user_id=key.created_by or key.id,
            email="api-key",
            display_name=f"API key: {key.name}",
            role=key.role,
            auth_type="api_key",
            scopes=list(key.scopes),
            api_key_id=key.id,
        )

    def authorize(self, principal: Principal, permission: Permission) -> None:
        if principal.auth_type == "api_key":
            scopes = principal.scopes or []
            scope_ok = "*" in scopes or permission.value in scopes
            if not scope_ok or not role_has_permission(Role(principal.role), permission):
                raise PermissionDeniedError(f"Missing permission: {permission.value}")
            return
        if not role_has_permission(Role(principal.role), permission):
            raise PermissionDeniedError(f"Missing permission: {permission.value}")

    # ---- organizations & members ----
    def profile_context(
        self, principal: Principal
    ) -> tuple[Organization | None, list[tuple[Organization, str]], list[str]]:
        """Return the current organization, switchable organizations and effective permissions."""
        organization = self.repo.get_organization(principal.organization_id)
        if principal.auth_type == "session":
            organizations = self.list_organizations(principal)
        else:
            organizations = [(organization, principal.role)] if organization is not None else []
        permissions = sorted(p.value for p in Permission if has_permission(principal, p))
        return organization, organizations, permissions

    def list_audit_events(
        self, principal: Principal, limit: int = 50, cursor: str | None = None
    ) -> Page[AuditEvent]:
        self.authorize(principal, Permission.AUDIT_READ)
        return self.repo.list_audit_events(
            principal.organization_id, max(1, min(int(limit), 200)), cursor
        )

    def create_organization(
        self, principal: Principal, name: str
    ) -> tuple[Organization, Membership]:
        if principal.auth_type != "session":
            raise PermissionDeniedError("API keys cannot create organizations")
        name = name.strip()
        if not name or len(name) > 120:
            raise RuleError("Organization name is required and must be at most 120 characters")
        slug = slugify(name)
        if self.repo.get_organization_by_slug(slug) is not None:
            slug = f"{slug}-{secrets.token_hex(2)}"
        org = self.repo.create_organization(name, slug, principal.user_id, _now())
        membership = self.repo.get_membership(principal.user_id, org.id)
        assert membership is not None
        self._audit(
            org.id,
            principal.user_id,
            "organization.created",
            "organization",
            org.id,
            {"name": name},
        )
        self.repo.commit()
        return org, membership

    def list_organizations(self, principal: Principal) -> list[tuple[Organization, str]]:
        memberships = self.repo.list_memberships_for_user(principal.user_id)
        return [(org, m.role) for m, org in memberships]

    def switch_organization(
        self, principal: Principal, organization_slug: str
    ) -> tuple[Organization, Membership]:
        if principal.auth_type != "session" or principal.user_id == "api-key":
            raise PermissionDeniedError("API keys cannot switch workspaces")
        if not principal.session_id:
            raise PermissionDeniedError("A browser session is required to switch workspaces")
        slug = (organization_slug or "").strip().lower()
        if not slug:
            raise RuleError("organization_slug is required")
        org = self.repo.get_organization_by_slug(slug)
        if org is None:
            raise NotFoundError("Workspace not found")
        membership = self.repo.get_membership(principal.user_id, org.id)
        if membership is None:
            # Do not reveal whether the workspace exists to non-members.
            raise NotFoundError("Workspace not found")
        if principal.organization_id == org.id:
            return org, membership
        updated = self.repo.switch_session_organization(principal.session_id, org.id)
        if updated is None:
            raise NotFoundError("Session not found")
        self._audit(
            org.id,
            principal.user_id,
            "auth.workspace_switched",
            "organization",
            org.id,
            {"from": principal.organization_slug, "to": org.slug},
        )
        self.repo.commit()
        return org, membership

    def list_members(self, principal: Principal, limit: int = 200) -> list[tuple[Membership, User]]:
        self.authorize(principal, Permission.MEMBERS_READ)
        return self.repo.list_members(principal.organization_id, max(1, min(int(limit), 500)))

    def create_member(
        self, principal: Principal, email: str, display_name: str, password: str, role: str
    ) -> tuple[User, Membership]:
        self.authorize(principal, Permission.MEMBERS_WRITE)
        role = _validate_role(role)
        if ROLE_RANK[role] > ROLE_RANK[principal.role]:
            raise PermissionDeniedError("Cannot grant a role higher than your own")
        if role == Role.OWNER.value and principal.role != Role.OWNER.value:
            raise PermissionDeniedError("Only an OWNER can grant the OWNER role")
        email = _validate_email(email)
        display_name = display_name.strip()
        if not display_name or len(display_name) > 120:
            raise RuleError("Display name is required")
        if self.repo.get_user_by_email(email) is not None:
            raise ConflictError("A user with this email already exists")
        try:
            password_hash = hash_password(password)
        except ValueError as exc:
            raise RuleError(str(exc)) from exc
        now = _now()
        user, membership = self.repo.create_member(
            principal.organization_id, email, display_name, password_hash, role, now
        )
        self._audit(
            principal.organization_id,
            principal.user_id,
            "member.created",
            "user",
            user.id,
            {"role": role, "email": email},
        )
        self.repo.commit()
        return user, membership

    def update_member_role(
        self, principal: Principal, user_id: str, role: str
    ) -> tuple[Membership, User]:
        self.authorize(principal, Permission.MEMBERS_WRITE)
        role = _validate_role(role)
        if ROLE_RANK[role] > ROLE_RANK[principal.role]:
            raise PermissionDeniedError("Cannot grant a role higher than your own")
        target = self.repo.get_membership(user_id, principal.organization_id)
        if target is None:
            raise NotFoundError("Member not found")
        if target.role == Role.OWNER.value and principal.role != Role.OWNER.value:
            raise PermissionDeniedError("Only an OWNER can modify an OWNER")
        if target.role == Role.OWNER.value and role != Role.OWNER.value:
            owners = self.repo.count_members_with_role(principal.organization_id, Role.OWNER.value)
            if owners <= 1:
                raise ConflictError("An organization must keep at least one OWNER")
        updated = self.repo.update_member_role(principal.organization_id, user_id, role)
        if updated is None:
            raise NotFoundError("Member not found")
        user = self.repo.get_user(user_id)
        if user is None:
            raise NotFoundError("Member not found")
        self._audit(
            principal.organization_id,
            principal.user_id,
            "member.role_changed",
            "user",
            user_id,
            {"old_role": target.role, "new_role": role},
        )
        self.repo.commit()
        return updated, user

    # ---- invitations ----
    def create_invitation(
        self, principal: Principal, email: str, role: str, expires_in_days: int = 7
    ) -> tuple[Invitation, str, bool]:
        self.authorize(principal, Permission.MEMBERS_WRITE)
        role = _validate_role(role)
        if ROLE_RANK[role] > ROLE_RANK[principal.role]:
            raise PermissionDeniedError("Cannot grant a role higher than your own")
        if role == Role.OWNER.value and principal.role != Role.OWNER.value:
            raise PermissionDeniedError("Only an OWNER can grant the OWNER role")
        email = _validate_email(email)
        if (
            isinstance(expires_in_days, bool)
            or not isinstance(expires_in_days, int)
            or expires_in_days < 1
            or expires_in_days > MAX_INVITATION_DAYS
        ):
            raise RuleError(f"expires_in_days must be between 1 and {MAX_INVITATION_DAYS}")
        now = _now()
        if self.repo.find_pending_invitation(principal.organization_id, email, now) is not None:
            raise ConflictError(
                "A pending invitation for this email already exists in this workspace"
            )
        existing_user = self.repo.get_user_by_email(email)
        if existing_user is not None and (
            self.repo.get_membership(existing_user.id, principal.organization_id) is not None
        ):
            raise ConflictError("This user is already a member of this workspace")
        token = secrets.token_urlsafe(32)
        expires_at = now + timedelta(days=expires_in_days)
        invitation = self.repo.create_invitation(
            principal.organization_id,
            email,
            role,
            hash_session_token(token),
            principal.user_id,
            expires_at,
            now,
        )
        self._audit(
            principal.organization_id,
            principal.user_id,
            "invitation.created",
            "invitation",
            invitation.id,
            {"email": email, "role": role, "expires_at": expires_at.isoformat()},
        )
        self.repo.commit()
        org = self.repo.get_organization(principal.organization_id)
        email_sent = self._send_invitation_email(
            invitation, token, org.name if org is not None else "DataSentinel"
        )
        return invitation, token, email_sent

    def list_invitations(self, principal: Principal, limit: int = 100) -> list[Invitation]:
        self.authorize(principal, Permission.MEMBERS_READ)
        return self.repo.list_invitations(principal.organization_id, max(1, min(int(limit), 200)))

    def revoke_invitation(self, principal: Principal, invitation_id: str) -> Invitation:
        self.authorize(principal, Permission.MEMBERS_WRITE)
        now = _now()
        invitation = self.repo.revoke_invitation(principal.organization_id, invitation_id, now)
        if invitation is None:
            raise NotFoundError("Pending invitation not found")
        self._audit(
            principal.organization_id,
            principal.user_id,
            "invitation.revoked",
            "invitation",
            invitation.id,
            {"email": invitation.email, "role": invitation.role},
        )
        self.repo.commit()
        return invitation

    def accept_invitation(
        self,
        principal: Principal | None,
        token: str,
        password: str | None = None,
        display_name: str | None = None,
    ) -> AuthResult:
        now = _now()
        invitation = (
            self.repo.get_invitation_by_token_hash(hash_session_token(token.strip()))
            if token and token.strip()
            else None
        )
        if (
            invitation is None
            or invitation.accepted_at is not None
            or invitation.revoked_at is not None
            or invitation.expires_at <= now
        ):
            raise RuleError("Invitation is invalid, expired, or already used")
        org = self.repo.get_organization(invitation.organization_id)
        if org is None:
            raise RuleError("Invitation is invalid, expired, or already used")

        if principal is not None:
            if principal.auth_type != "session":
                raise PermissionDeniedError("API keys cannot accept invitations")
            if principal.email.lower() != invitation.email.lower():
                raise PermissionDeniedError(
                    "This invitation was issued for a different email address"
                )
            if self.repo.get_membership(principal.user_id, invitation.organization_id) is not None:
                raise ConflictError("You are already a member of this workspace")
            membership = self.repo.add_existing_user_membership(
                invitation.organization_id, principal.user_id, invitation.role, now
            )
            if membership is None:
                raise ConflictError("You are already a member of this workspace")
            if not self.repo.accept_invitation_record(invitation.id, now):
                self.repo.rollback()
                raise RuleError("Invitation is invalid, expired, or already used")
            user = self.repo.get_user(principal.user_id)
            assert user is not None
            session = None
            if principal.session_id:
                session = self.repo.switch_session_organization(
                    principal.session_id, invitation.organization_id
                )
            if session is None:
                self.repo.rollback()
                raise RuleError("Session is no longer valid; sign in and try again")
            self._audit(
                invitation.organization_id,
                user.id,
                "invitation.accepted",
                "invitation",
                invitation.id,
                {"email": invitation.email, "role": invitation.role},
            )
            self.repo.commit()
            return AuthResult(
                user=user,
                organization=org,
                membership=membership,
                session=session,
                session_token="",
                csrf_token="",
            )

        display = (display_name or "").strip()
        if not display or len(display) > 120:
            raise RuleError("Display name is required (at most 120 characters)")
        if not password:
            raise RuleError("Password is required to create your account")
        if self.repo.get_user_by_email(invitation.email) is not None:
            raise ConflictError(
                "An account with this email already exists. "
                "Sign in, then open the invitation link again."
            )
        try:
            password_hash = hash_password(password)
        except ValueError as exc:
            raise RuleError(str(exc)) from exc
        user, membership = self.repo.create_member(
            invitation.organization_id,
            invitation.email,
            display,
            password_hash,
            invitation.role,
            now,
        )
        if not self.repo.accept_invitation_record(invitation.id, now):
            self.repo.rollback()
            raise RuleError("Invitation is invalid, expired, or already used")
        self._audit(
            invitation.organization_id,
            user.id,
            "invitation.accepted",
            "invitation",
            invitation.id,
            {"email": invitation.email, "role": invitation.role},
        )
        result = self._issue_session(user, org, membership, now)
        self.repo.commit()
        return result

    def _send_invitation_email(self, invitation: Invitation, token: str, org_name: str) -> bool:
        settings = self.settings
        if settings is None or not settings.smtp_host:
            return False
        base = settings.public_base_url.rstrip("/")
        link = f"{base}/accept-invite?token={token}"
        subject = f"[DataSentinel] You were invited to {org_name}"
        body = "\n".join(
            [
                f"You were invited to join the DataSentinel workspace '{org_name}' "
                f"as {invitation.role}.",
                "",
                f"Accept the invitation (valid until {invitation.expires_at.isoformat()}):",
                link,
                "",
                "If you did not expect this invitation, ignore this message.",
            ]
        )
        try:
            self.email_sender.send(
                host=settings.smtp_host,
                port=settings.smtp_port,
                starttls=settings.smtp_starttls,
                username=settings.smtp_username,
                password=settings.smtp_password,
                from_addr=settings.smtp_from,
                recipients=[invitation.email],
                subject=subject,
                body=body,
            )
            return True
        except OutboundEmailError as exc:
            log.warning("invitation_email_failed", error=exc.reason)
            return False
        except Exception as exc:  # best-effort: creator still receives the link once
            log.warning("invitation_email_failed", error=exc.__class__.__name__)
            return False

    # ---- API keys ----
    def create_api_key(
        self,
        principal: Principal,
        name: str,
        scopes: list[str] | None,
        expires_in_days: int | None,
        role: str | None = None,
    ) -> tuple[ApiKey, str]:
        self.authorize(principal, Permission.APIKEYS_WRITE)
        name = name.strip()
        if not name or len(name) > 120:
            raise RuleError("API key name is required and must be at most 120 characters")
        if not scopes:
            raise RuleError(
                "At least one scope is required (use ['*'] for full access within the role)"
            )
        valid_scopes = {p.value for p in Permission}
        cleaned_scopes: list[str] = []
        for scope in scopes:
            if scope != "*" and scope not in valid_scopes:
                raise RuleError(f"Unknown scope '{scope}'")
            cleaned_scopes.append(scope)
        key_role = _validate_role(role or principal.role)
        if ROLE_RANK[key_role] > ROLE_RANK[principal.role]:
            raise PermissionDeniedError("API key role cannot exceed the creating user's role")
        expires_at = None
        if expires_in_days is not None:
            if expires_in_days < 1 or expires_in_days > 3650:
                raise RuleError("expires_in_days must be between 1 and 3650")
            expires_at = _now() + timedelta(days=expires_in_days)
        secret, prefix, key_hash = generate_api_key()
        key = self.repo.create_api_key(
            principal.organization_id,
            name,
            prefix,
            key_hash,
            cleaned_scopes,
            key_role,
            principal.user_id,
            expires_at,
            _now(),
        )
        self._audit(
            principal.organization_id,
            principal.user_id,
            "api_key.created",
            "api_key",
            key.id,
            {"name": name, "scopes": cleaned_scopes, "role": key_role},
        )
        self.repo.commit()
        return key, secret

    def list_api_keys(self, principal: Principal, limit: int, cursor: str | None) -> Page[ApiKey]:
        self.authorize(principal, Permission.APIKEYS_READ)
        page: Page[ApiKey] = self.repo.list_api_keys(principal.organization_id, limit, cursor)
        # Never expose hashes.
        for item in page.items:
            item.key_hash = ""
        return page

    def revoke_api_key(self, principal: Principal, key_id: str) -> ApiKey:
        self.authorize(principal, Permission.APIKEYS_WRITE)
        key = self.repo.revoke_api_key(principal.organization_id, key_id, _now())
        if key is None:
            raise NotFoundError("API key not found")
        self._audit(
            principal.organization_id, principal.user_id, "api_key.revoked", "api_key", key_id, {}
        )
        self.repo.commit()
        key.key_hash = ""
        return key

    def _audit(
        self,
        organization_id: str,
        actor_id: str | None,
        action: str,
        target_type: str,
        target_id: str,
        metadata: dict[str, object],
    ) -> None:
        from datasentinel_application.models import AuditEvent as AuditEventModel

        self.repo.add_audit_event(
            AuditEventModel(
                id=str(uuid.uuid4()),
                organization_id=organization_id,
                actor_id=actor_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                metadata_safe_json=metadata,
                created_at=_now(),
            )
        )


__all__ = ["ROLE_RANK", "AuthResult", "AuthService", "slugify"]
