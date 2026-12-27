from __future__ import annotations

from datasentinel_application.auth import AuthResult, AuthService
from datasentinel_application.models import Principal
from datasentinel_application.settings import Settings
from fastapi import APIRouter, Depends, Query, Request, Response, status

from datasentinel_api.dependencies import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    auth_service,
    get_app_state,
    get_optional_principal,
    get_principal,
)
from datasentinel_api.errors import ApiError
from datasentinel_api.rate_limit import client_key, enforce_rate_limit
from datasentinel_api.schemas import (
    AcceptInvitationRequest,
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    AuditEventOut,
    AuthResponse,
    BootstrapRequest,
    BootstrapStatusOut,
    ChangePasswordRequest,
    InvitationCreate,
    InvitationCreated,
    InvitationOut,
    LoginRequest,
    MemberCreate,
    MemberOut,
    MemberRoleUpdate,
    MeResponse,
    OrganizationCreate,
    OrganizationMembershipOut,
    OrganizationOut,
    PageOut,
    SwitchOrganizationRequest,
    UpdateProfileRequest,
    UserOut,
)
from datasentinel_api.version import APP_VERSION

router = APIRouter(prefix="/api/v1", tags=["auth"])


def _set_auth_cookies(response: Response, result: AuthResult, settings: Settings) -> None:
    max_age = settings.session_ttl_hours * 3600
    secure = settings.public_base_url.startswith("https://")
    response.set_cookie(
        SESSION_COOKIE,
        result.session_token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        result.csrf_token,
        max_age=max_age,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    secure = settings.public_base_url.startswith("https://")
    response.delete_cookie(SESSION_COOKIE, path="/", secure=secure, httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=secure, httponly=False, samesite="lax")


def _auth_response(result: AuthResult) -> AuthResponse:
    return AuthResponse(
        user=UserOut.model_validate(result.user),
        organization=OrganizationOut.model_validate(result.organization),
        role=result.membership.role,
        csrf_token=result.csrf_token,
    )


@router.get("/auth/bootstrap-status", response_model=BootstrapStatusOut)
def bootstrap_status(
    request: Request, auth: AuthService = Depends(auth_service)
) -> BootstrapStatusOut:
    svc = auth
    return BootstrapStatusOut(bootstrapped=svc.bootstrap_status(), version=APP_VERSION)


@router.post("/auth/bootstrap", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def bootstrap(
    body: BootstrapRequest,
    request: Request,
    response: Response,
    auth: AuthService = Depends(auth_service),
) -> AuthResponse:
    enforce_rate_limit(request, f"auth:bootstrap:{client_key(request)}", 10, 60)
    svc = auth
    result = svc.bootstrap(body.organization_name, body.email, body.display_name, body.password)
    _set_auth_cookies(response, result, get_app_state(request).settings)
    return _auth_response(result)


@router.post("/auth/login", response_model=AuthResponse)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    auth: AuthService = Depends(auth_service),
) -> AuthResponse:
    enforce_rate_limit(request, f"auth:login:{client_key(request)}", 10, 60)
    svc = auth
    result = svc.login(body.email, body.password, body.organization_slug)
    if result is None:
        raise ApiError(401, "invalid_credentials", "Invalid email or password")
    _set_auth_cookies(response, result, get_app_state(request).settings)
    return _auth_response(result)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> Response:
    svc = auth
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        svc.logout(token)
    _clear_auth_cookies(response, get_app_state(request).settings)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/auth/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: ChangePasswordRequest,
    request: Request,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> Response:
    enforce_rate_limit(request, f"auth:change-password:{principal.user_id}", 10, 60)
    svc = auth
    svc.change_password(principal, body.current_password, body.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _me_response(
    request: Request,
    principal: Principal,
    svc: AuthService,
    *,
    display_name: str | None = None,
) -> MeResponse:
    org, orgs, permissions = svc.profile_context(principal)
    return MeResponse(
        user_id=principal.user_id,
        email=principal.email,
        display_name=display_name if display_name is not None else principal.display_name,
        role=principal.role,
        auth_type=principal.auth_type,
        organization=OrganizationMembershipOut(
            id=principal.organization_id,
            name=org.name if org is not None else principal.organization_slug,
            slug=principal.organization_slug,
            role=principal.role,
        ),
        organizations=[
            OrganizationMembershipOut(id=o.id, name=o.name, slug=o.slug, role=role)
            for o, role in orgs
        ],
        permissions=permissions,
        csrf_token=request.cookies.get(CSRF_COOKIE) if principal.auth_type == "session" else None,
    )


@router.get("/auth/me", response_model=MeResponse)
def me(
    request: Request,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> MeResponse:
    svc = auth
    return _me_response(request, principal, svc)


@router.patch("/auth/me", response_model=MeResponse)
def update_profile(
    body: UpdateProfileRequest,
    request: Request,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> MeResponse:
    svc = auth
    user = svc.update_profile(principal, body.display_name)
    return _me_response(request, principal, svc, display_name=user.display_name)


# ---- organizations, members, API keys, audit ----
@router.get("/organizations", response_model=list[OrganizationMembershipOut])
def list_organizations(
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> list[OrganizationMembershipOut]:
    svc = auth
    orgs = svc.list_organizations(principal) if principal.auth_type == "session" else []
    return [OrganizationMembershipOut(id=o.id, name=o.name, slug=o.slug, role=r) for o, r in orgs]


@router.post("/organizations", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
def create_organization(
    body: OrganizationCreate,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> OrganizationOut:
    svc = auth
    org, _ = svc.create_organization(principal, body.name)
    return OrganizationOut.model_validate(org)


@router.post("/auth/switch-organization", response_model=OrganizationMembershipOut)
def switch_organization(
    body: SwitchOrganizationRequest,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> OrganizationMembershipOut:
    svc = auth
    org, membership = svc.switch_organization(principal, body.organization_slug)
    return OrganizationMembershipOut(id=org.id, name=org.name, slug=org.slug, role=membership.role)


@router.get("/members", response_model=list[MemberOut])
def list_members(
    limit: int = Query(default=200, ge=1, le=500),
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> list[MemberOut]:
    svc = auth
    return [
        MemberOut(
            user_id=u.id,
            email=u.email,
            display_name=u.display_name,
            role=m.role,
            created_at=m.created_at,
        )
        for m, u in svc.list_members(principal, limit)
    ]


@router.post("/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
def create_member(
    body: MemberCreate,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> MemberOut:
    svc = auth
    user, membership = svc.create_member(
        principal, body.email, body.display_name, body.password, body.role
    )
    return MemberOut(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=membership.role,
        created_at=membership.created_at,
    )


@router.patch("/members/{user_id}", response_model=MemberOut)
def update_member_role(
    user_id: str,
    body: MemberRoleUpdate,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> MemberOut:
    svc = auth
    membership, user = svc.update_member_role(principal, user_id, body.role)
    return MemberOut(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=membership.role,
        created_at=membership.created_at,
    )


# ---- invitations ----
@router.post("/invitations", response_model=InvitationCreated, status_code=status.HTTP_201_CREATED)
def create_invitation(
    body: InvitationCreate,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> InvitationCreated:
    svc = auth
    invitation, token, email_sent = svc.create_invitation(
        principal, body.email, body.role, body.expires_in_days
    )
    return InvitationCreated(
        **InvitationOut.model_validate(invitation).model_dump(), token=token, email_sent=email_sent
    )


@router.get("/invitations", response_model=list[InvitationOut])
def list_invitations(
    limit: int = 100,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> list[InvitationOut]:
    svc = auth
    return [InvitationOut.model_validate(i) for i in svc.list_invitations(principal, limit)]


@router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(
    invitation_id: str,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> Response:
    svc = auth
    svc.revoke_invitation(principal, invitation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invitations/accept", response_model=AuthResponse)
def accept_invitation(
    body: AcceptInvitationRequest,
    request: Request,
    response: Response,
    principal: Principal | None = Depends(get_optional_principal),
    auth: AuthService = Depends(auth_service),
) -> AuthResponse:
    enforce_rate_limit(request, f"invitation-accept:{client_key(request)}", 10, 60)
    svc = auth
    result = svc.accept_invitation(principal, body.token, body.password, body.display_name)
    settings = get_app_state(request).settings
    if result.session_token:
        _set_auth_cookies(response, result, settings)
    elif not result.csrf_token:
        result.csrf_token = request.cookies.get(CSRF_COOKIE, "")
    return _auth_response(result)


@router.get("/api-keys", response_model=PageOut[ApiKeyOut])
def list_api_keys(
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> PageOut[ApiKeyOut]:
    svc = auth
    page = svc.list_api_keys(principal, limit, cursor)
    return PageOut[ApiKeyOut](
        items=[ApiKeyOut.model_validate(k) for k in page.items], next_cursor=page.next_cursor
    )


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=status.HTTP_201_CREATED)
def create_api_key(
    body: ApiKeyCreate,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> ApiKeyCreated:
    svc = auth
    key, secret = svc.create_api_key(
        principal, body.name, body.scopes, body.expires_in_days, body.role
    )
    return ApiKeyCreated(**ApiKeyOut.model_validate(key).model_dump(), secret=secret)


@router.delete("/api-keys/{key_id}", response_model=ApiKeyOut)
def revoke_api_key(
    key_id: str,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> ApiKeyOut:
    svc = auth
    return ApiKeyOut.model_validate(svc.revoke_api_key(principal, key_id))


@router.get("/audit-events", response_model=PageOut[AuditEventOut])
def list_audit_events(
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(auth_service),
) -> PageOut[AuditEventOut]:
    svc = auth
    page = svc.list_audit_events(principal, limit, cursor)
    return PageOut[AuditEventOut](
        items=[AuditEventOut.model_validate(e) for e in page.items], next_cursor=page.next_cursor
    )
