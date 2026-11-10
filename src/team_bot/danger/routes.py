"""Approval decisions, bypass grants, the audit log and the internal MCP endpoint."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.chats.service import get_membership
from team_bot.danger.broker import active_grants, audit
from team_bot.danger.rules import RULES_BY_ID
from team_bot.db import utcnow
from team_bot.models import Approval, AuditLog, Bot, BypassGrant, User
from team_bot.tools.registry import ToolError, call_tool

router = APIRouter(prefix="/api", tags=["danger"])


class DecisionIn(BaseModel):
    """A human's answer to an approval card."""

    approve: bool
    bypass: Literal["1h", "1d", "7d", "forever"] | None = None


class GrantOut(BaseModel):
    """An active bypass grant."""

    id: int
    bot_id: int
    bot_name: str
    user_id: int
    user_name: str
    category: str
    label: str
    expires_at: datetime | None
    created_at: datetime


class AuditOut(BaseModel):
    """An audit log entry."""

    id: int
    action: str
    actor_name: str | None
    bot_name: str | None
    chat_id: int | None
    detail: dict
    created_at: datetime


def _require_member(session, chat_id: int, user: User) -> None:
    if get_membership(session, chat_id, user.id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "chat_not_found")


def _name(session, model, pk: int | None, attr: str) -> str | None:
    obj = session.get(model, pk) if pk else None
    return getattr(obj, attr) if obj else None


@router.post("/approvals/{approval_id}")
def decide(
    approval_id: int, body: DecisionIn, request: Request, session: SessionDep, user: CurrentUser
) -> dict:
    """Approves or denies a pending approval; any human in the chat may answer."""
    approval = session.get(Approval, approval_id)
    if approval is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "approval_not_found")
    _require_member(session, approval.chat_id, user)
    request.app.state.broker.decide(session, approval, user, body.approve, body.bypass)
    return {"id": approval.id, "status": approval.status}


@router.get("/chats/{chat_id}/bypass")
def list_grants(chat_id: int, session: SessionDep, user: CurrentUser) -> list[GrantOut]:
    """Lists the chat's active bypass grants."""
    _require_member(session, chat_id, user)
    return [
        GrantOut(
            id=g.id,
            bot_id=g.bot_id,
            bot_name=_name(session, Bot, g.bot_id, "name") or "",
            user_id=g.user_id,
            user_name=_name(session, User, g.user_id, "display_name") or "",
            category=g.category,
            label=RULES_BY_ID[g.category].label if g.category in RULES_BY_ID else g.category,
            expires_at=g.expires_at,
            created_at=g.created_at,
        )
        for g in active_grants(session, chat_id)
    ]


@router.delete("/bypass/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_grant(grant_id: int, session: SessionDep, user: CurrentUser) -> None:
    """Revokes a grant; any human in its chat may do so."""
    grant = session.get(BypassGrant, grant_id)
    if grant is None or grant.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "grant_not_found")
    _require_member(session, grant.chat_id, user)
    grant.revoked_at = utcnow()
    audit(
        session,
        "bypass.revoked",
        actor_id=user.id,
        bot_id=grant.bot_id,
        chat_id=grant.chat_id,
        categories=[grant.category],
        grant=grant.id,
    )
    session.commit()


@router.get("/audit")
def list_audit(
    session: SessionDep,
    user: CurrentUser,
    chat_id: int | None = None,
    before: int | None = None,
    limit: int = 100,
) -> list[AuditOut]:
    """Lists audit entries: admins see everything, others only their chats'."""
    query = select(AuditLog)
    if chat_id is not None:
        if not user.is_admin:
            _require_member(session, chat_id, user)
        query = query.where(AuditLog.chat_id == chat_id)
    elif not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "admin_required")
    if before:
        query = query.where(AuditLog.id < before)
    rows = session.scalars(query.order_by(AuditLog.id.desc()).limit(min(limit, 500)))
    return [
        AuditOut(
            id=r.id,
            action=r.action,
            actor_name=_name(session, User, r.actor_id, "display_name"),
            bot_name=_name(session, Bot, r.bot_id, "name"),
            chat_id=r.chat_id,
            detail=r.detail or {},
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/internal/mcp/{tool}", include_in_schema=False)
async def mcp_call(
    tool: str, args: dict, request: Request, authorization: str = Header(default="")
) -> dict:
    """Runs a team-bot tool for the turn identified by the bearer run token."""
    token = authorization.removeprefix("Bearer ").strip()
    run = request.app.state.runner.run_for_token(token)
    if run is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid_run_token")
    try:
        return {"text": await call_tool(request.app.state, run, tool, args)}
    except ToolError as exc:
        return {"error": str(exc)}
