"""Registering browsers for Web Push."""

from typing import Annotated

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.models import PushSubscription

router = APIRouter(prefix="/api/push", tags=["push"])


class Keys(BaseModel):
    """Browser keys from ``PushSubscription.toJSON()``."""

    p256dh: Annotated[str, Field(min_length=1, max_length=200)]
    auth: Annotated[str, Field(min_length=1, max_length=100)]


class SubscriptionIn(BaseModel):
    """A browser push subscription."""

    endpoint: Annotated[str, Field(pattern=r"^https://", max_length=1000)]
    keys: Keys


class EndpointIn(BaseModel):
    """Identifies a subscription to remove."""

    endpoint: Annotated[str, Field(max_length=1000)]


@router.get("/key")
def public_key(request: Request, _: CurrentUser) -> dict:
    """Returns the VAPID public key browsers subscribe with."""
    return {"key": request.app.state.pusher.public_key}


@router.post("/subscribe", status_code=status.HTTP_204_NO_CONTENT)
def subscribe(
    body: SubscriptionIn, request: Request, session: SessionDep, user: CurrentUser
) -> Response:
    """Registers (or re-assigns) a browser endpoint for the caller."""
    sub = session.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    sub = sub or PushSubscription(endpoint=body.endpoint)
    sub.user_id = user.id
    sub.p256dh = body.keys.p256dh
    sub.auth = body.keys.auth
    sub.user_agent = request.headers.get("user-agent", "")[:500]
    session.add(sub)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/unsubscribe", status_code=status.HTTP_204_NO_CONTENT)
def unsubscribe(body: EndpointIn, session: SessionDep, user: CurrentUser) -> Response:
    """Removes one of the caller's endpoints."""
    session.execute(
        delete(PushSubscription).where(
            PushSubscription.endpoint == body.endpoint, PushSubscription.user_id == user.id
        )
    )
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
