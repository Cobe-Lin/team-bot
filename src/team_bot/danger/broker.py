"""Permission broker: decides every tool call, asking a human when needed.

Flow per call (design §5):

1. No danger rule matches → allow.
2. Every matched category has a live bypass grant → allow and audit.
3. Otherwise post an approval card and wait, without timeout, until a human
   in the chat decides or the turn is interrupted.
"""

import asyncio
from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from team_bot.chats.service import broadcast_update, get_membership, post_message
from team_bot.danger.rules import MatchContext, Rule, effective_rules, match_rules
from team_bot.db import utcnow
from team_bot.harness.base import Approver, ToolRequest
from team_bot.models import Approval, AuditLog, Bot, BypassGrant, Chat, Message, Project, User

TEAM_BOT_MCP = "team-bot"
"""Name of the MCP server team-bot attaches to every turn."""

BYPASS_DURATIONS: dict[str, timedelta | None] = {
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
    "7d": timedelta(days=7),
    "forever": None,
}


def audit(
    session: Session,
    action: str,
    *,
    actor_id: int | None = None,
    bot_id: int | None = None,
    chat_id: int | None = None,
    **detail,
) -> None:
    """Appends an audit record (the caller commits)."""
    session.add(
        AuditLog(actor_id=actor_id, bot_id=bot_id, chat_id=chat_id, action=action, detail=detail)
    )


def rules_for(session: Session, bot: Bot, chat: Chat) -> list[Rule]:
    """Merges bot and project overrides onto the built-in rules."""
    configs = [bot.danger_config or {}]
    if chat.project_id and (project := session.get(Project, chat.project_id)):
        configs.append(project.danger_config or {})
    merged = {
        "disabled": [d for c in configs for d in c.get("disabled") or []],
        "extra": [e for c in configs for e in c.get("extra") or []],
    }
    return effective_rules(merged)


def active_grants(session: Session, chat_id: int, bot_id: int | None = None) -> list[BypassGrant]:
    """Unexpired, unrevoked grants whose granter is still in the chat."""
    now = utcnow()
    query = select(BypassGrant).where(
        BypassGrant.chat_id == chat_id,
        BypassGrant.revoked_at.is_(None),
        or_(BypassGrant.expires_at.is_(None), BypassGrant.expires_at > now),
    )
    if bot_id is not None:
        query = query.where(BypassGrant.bot_id == bot_id)
    grants = session.scalars(query.order_by(BypassGrant.id)).all()
    return [g for g in grants if get_membership(session, chat_id, g.user_id)]


def is_team_bot_tool(req: ToolRequest) -> bool:
    """Whether the call targets team-bot's own MCP server (checked server-side)."""
    return req.kind == "mcp" and req.tool.startswith(f"mcp__{TEAM_BOT_MCP}__")


def card_meta(session: Session, approval: Approval, labels: dict[str, str]) -> dict:
    """Serializes an approval for its chat card."""
    decider = session.get(User, approval.decided_by) if approval.decided_by else None
    return {
        "approval_id": approval.id,
        "status": approval.status,
        "tool": approval.tool,
        "summary": approval.summary,
        "categories": [{"id": c, "label": labels.get(c, c)} for c in approval.categories],
        "decided_by": decider.display_name if decider else None,
    }


class Broker:
    """Owns pending approvals and the futures their turns wait on.

    Args:
        app_state: The FastAPI ``app.state`` (session factory, hub).
    """

    def __init__(self, app_state) -> None:
        """Creates a broker with no pending waits."""
        self._state = app_state
        self._waiters: dict[int, asyncio.Future[bool]] = {}

    def approver(self, run) -> Approver:
        """Returns the approver drivers call for ``run``'s tool requests."""

        async def approve(req: ToolRequest) -> bool:
            if is_team_bot_tool(req):
                return True
            return await self.check(run, req)

        return approve

    async def check(self, run, req: ToolRequest) -> bool:
        """Decides one tool call, waiting for a human if a rule matches."""
        state = self._state
        with state.session_factory() as session:
            bot = session.get(Bot, run.bot_id)
            chat = session.get(Chat, run.chat_id)
            if bot is None or chat is None:
                return False
            ctx = MatchContext(writable_roots=(run.context.cwd, *run.context.writable_roots))
            hits = match_rules(req, rules_for(session, bot, chat), ctx)
            if not hits:
                return True
            cats = list(dict.fromkeys(r.id for r in hits))
            granted = {g.category for g in active_grants(session, chat.id, bot.id)}
            if set(cats) <= granted:
                audit(
                    session,
                    "bypass.used",
                    bot_id=bot.id,
                    chat_id=chat.id,
                    categories=cats,
                    summary=req.summary[:500],
                )
                session.commit()
                return True
            approval = Approval(
                chat_id=chat.id,
                bot_id=bot.id,
                run_id=run.run_id,
                tool=req.tool[:200],
                summary=(req.summary or req.command or req.tool)[:2000],
                input=_trim(req.input),
                categories=cats,
            )
            session.add(approval)
            session.flush()
            labels = {r.id: r.label for r in hits}
            card = post_message(
                session,
                state.hub,
                chat,
                bot_id=bot.id,
                kind="approval",
                content=approval.summary,
                meta=card_meta(session, approval, labels),
            )
            approval.message_id = card.id
            audit(
                session, "approval.requested", bot_id=bot.id, chat_id=chat.id, approval=approval.id
            )
            session.commit()
            approval_id = approval.id

        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._waiters[approval_id] = future
        stop = asyncio.ensure_future(run.control.interrupted.wait())
        try:
            await asyncio.wait({future, stop}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
            self._waiters.pop(approval_id, None)
        if future.done():
            return future.result()
        with state.session_factory() as session:
            approval = session.get(Approval, approval_id)
            if approval and approval.status == "pending":
                approval.status = "cancelled"
                session.commit()
                self._refresh_card(session, approval)
        return False

    def decide(
        self, session: Session, approval: Approval, user: User, approve: bool, bypass: str | None
    ) -> None:
        """Records a human's decision and wakes the waiting turn.

        Args:
            session: Open session; committed here.
            approval: A pending approval.
            user: The deciding human (already checked to be in the chat).
            approve: Allow or deny.
            bypass: Optional key of :data:`BYPASS_DURATIONS` to also grant a
                bypass for the approval's categories.

        Raises:
            HTTPException: 409 ``approval_closed`` if already decided.
        """
        if approval.status != "pending":
            raise HTTPException(status.HTTP_409_CONFLICT, "approval_closed")
        approval.status = "approved" if approve else "denied"
        approval.decided_by = user.id
        approval.decided_at = utcnow()
        audit(
            session,
            f"approval.{approval.status}",
            actor_id=user.id,
            bot_id=approval.bot_id,
            chat_id=approval.chat_id,
            approval=approval.id,
            categories=approval.categories,
            summary=approval.summary[:500],
        )
        if approve and bypass and approval.bot_id:
            span = BYPASS_DURATIONS[bypass]
            expires: datetime | None = utcnow() + span if span else None
            for cat in approval.categories:
                session.add(
                    BypassGrant(
                        user_id=user.id,
                        bot_id=approval.bot_id,
                        chat_id=approval.chat_id,
                        category=cat,
                        expires_at=expires,
                    )
                )
            audit(
                session,
                "bypass.granted",
                actor_id=user.id,
                bot_id=approval.bot_id,
                chat_id=approval.chat_id,
                categories=approval.categories,
                duration=bypass,
            )
        session.commit()
        self._refresh_card(session, approval)
        future = self._waiters.get(approval.id)
        if future is not None:
            future.get_loop().call_soon_threadsafe(_resolve, future, approve)

    def cancel_stale(self, session: Session) -> None:
        """Cancels approvals left pending by a previous process."""
        for approval in session.scalars(select(Approval).where(Approval.status == "pending")):
            if approval.id not in self._waiters:
                approval.status = "cancelled"
                session.commit()
                self._refresh_card(session, approval)

    def _refresh_card(self, session: Session, approval: Approval) -> None:
        msg = session.get(Message, approval.message_id) if approval.message_id else None
        if msg is None:
            return
        labels = {c["id"]: c["label"] for c in (msg.meta or {}).get("categories", [])}
        msg.meta = card_meta(session, approval, labels)
        session.commit()
        broadcast_update(session, self._state.hub, msg)


def _resolve(future: asyncio.Future, value: bool) -> None:
    if not future.done():
        future.set_result(value)


def _trim(data: dict, limit: int = 4000) -> dict:
    """Keeps tool input small enough to store."""
    out = {}
    for key, value in list(data.items())[:20]:
        text = value if isinstance(value, str) else repr(value)
        out[str(key)[:100]] = text[:limit]
    return out
