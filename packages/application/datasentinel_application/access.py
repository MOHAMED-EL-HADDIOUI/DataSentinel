from __future__ import annotations

from datasentinel_domain.enums import Permission, Role, role_has_permission
from datasentinel_domain.errors import PermissionDeniedError

from datasentinel_application.models import Principal


def has_permission(principal: Principal, permission: Permission) -> bool:
    """RBAC + API-key scope decision enforced on every application use case."""
    try:
        role = Role(principal.role)
    except ValueError:
        return False
    if not role_has_permission(role, permission):
        return False
    if principal.auth_type == "api_key":
        scopes = principal.scopes or []
        return "*" in scopes or permission.value in scopes
    return True


def require_permission(principal: Principal, permission: Permission) -> None:
    if not has_permission(principal, permission):
        raise PermissionDeniedError(f"Missing permission: {permission.value}")
