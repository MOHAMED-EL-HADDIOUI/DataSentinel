from __future__ import annotations

from datasentinel_application.models import Principal
from datasentinel_application.notifications import NotificationService
from datasentinel_domain.errors import PermissionDeniedError, RuleError
from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from datasentinel_api.dependencies import get_principal, notification_service
from datasentinel_api.errors import ApiError
from datasentinel_api.rate_limit import client_key, enforce_rate_limit
from datasentinel_api.schemas import (
    ChannelCreate,
    ChannelOut,
    ChannelTestOut,
    ChannelUpdate,
    DeliveryOut,
    ItemsOut,
    PageOut,
    WebhookTestOut,
    WebhookTestRequest,
)

router = APIRouter(prefix="/api/v1", tags=["notifications"])


@router.get("/notification-channels", response_model=PageOut[ChannelOut])
def list_channels(
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> PageOut[ChannelOut]:
    page = notifications.list_channels(principal, min(max(limit, 1), 200), cursor)
    return PageOut[ChannelOut](
        items=[ChannelOut.model_validate(c) for c in page.items], next_cursor=page.next_cursor
    )


@router.get("/notification-channels/{channel_id}", response_model=ChannelOut)
def get_channel(
    channel_id: str,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> ChannelOut:
    return ChannelOut.model_validate(notifications.get_channel(principal, channel_id))


@router.post(
    "/notification-channels", response_model=ChannelOut, status_code=status.HTTP_201_CREATED
)
def create_channel(
    body: ChannelCreate,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> ChannelOut:
    channel = notifications.create_channel(
        principal, name=body.name, channel_type=body.type, config=body.config, secret=body.secret
    )
    return ChannelOut.model_validate(channel)


@router.patch("/notification-channels/{channel_id}", response_model=ChannelOut)
def update_channel(
    channel_id: str,
    body: ChannelUpdate,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> ChannelOut:
    channel = notifications.update_channel(
        principal, channel_id, body.model_dump(exclude_unset=True)
    )
    return ChannelOut.model_validate(channel)


@router.delete("/notification-channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(
    channel_id: str,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> Response:
    notifications.delete_channel(principal, channel_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/webhooks/test", response_model=WebhookTestOut)
def test_webhook(
    body: WebhookTestRequest,
    request: Request,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> WebhookTestOut:
    enforce_rate_limit(request, f"webhook-test:{principal.organization_id}", 20, 60)
    result = notifications.test_webhook(principal, body.url, body.signing_secret)
    return WebhookTestOut.model_validate(result)


@router.post("/notification-channels/{channel_id}/test", response_model=ChannelTestOut)
def test_channel(
    channel_id: str,
    request: Request,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> ChannelTestOut:
    enforce_rate_limit(request, f"channel-test:{principal.organization_id}", 20, 60)
    result = notifications.test_channel(principal, channel_id)
    return ChannelTestOut.model_validate(result)


@router.post("/integrations/slack/interactions")
async def slack_interactions(
    request: Request,
    notifications: NotificationService = Depends(notification_service),
) -> JSONResponse:
    """Slack Block Kit callback; authenticated by Slack request signature."""
    enforce_rate_limit(request, f"slack-interactions:{client_key(request)}", 60, 60)
    body = await request.body()
    try:
        text = notifications.handle_slack_interaction(
            body,
            request.headers.get("x-slack-request-timestamp", ""),
            request.headers.get("x-slack-signature", ""),
        )
    except PermissionDeniedError as exc:
        raise ApiError(401, "invalid_slack_signature", str(exc)) from exc
    except RuleError as exc:
        raise ApiError(422, "invalid_slack_payload", str(exc)) from exc
    return JSONResponse({"response_type": "in_channel", "replace_original": True, "text": text})


@router.post("/integrations/teams/actions")
async def teams_actions(
    request: Request,
    notifications: NotificationService = Depends(notification_service),
) -> JSONResponse:
    """Teams card action bridged by Power Automate (Bearer action token)."""
    enforce_rate_limit(request, f"teams-actions:{client_key(request)}", 60, 60)
    try:
        body = await request.json()
    except Exception as exc:
        raise ApiError(422, "invalid_teams_payload", "Request body must be JSON") from exc
    if not isinstance(body, dict):
        raise ApiError(422, "invalid_teams_payload", "Request body must be a JSON object")
    try:
        text = notifications.handle_teams_action(request.headers.get("authorization", ""), body)
    except PermissionDeniedError as exc:
        raise ApiError(401, "invalid_teams_token", str(exc)) from exc
    except RuleError as exc:
        raise ApiError(422, "invalid_teams_payload", str(exc)) from exc
    return JSONResponse({"ok": True, "text": text})


@router.get("/notification-deliveries", response_model=ItemsOut[DeliveryOut])
def list_deliveries(
    limit: int = 50,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> ItemsOut[DeliveryOut]:
    svc = notifications
    rows = svc.list_deliveries(principal, limit)
    return ItemsOut[DeliveryOut](items=[DeliveryOut.model_validate(d) for d in rows])


@router.post("/notification-deliveries/{delivery_id}/retry", response_model=DeliveryOut)
def retry_delivery(
    delivery_id: str,
    principal: Principal = Depends(get_principal),
    notifications: NotificationService = Depends(notification_service),
) -> DeliveryOut:
    return DeliveryOut.model_validate(notifications.retry_delivery(principal, delivery_id))
