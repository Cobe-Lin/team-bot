"""Viewing and managing registered meetings."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.bots.service import can_view_bot
from team_bot.meetings.service import PLATFORM_LABELS, check_meeting
from team_bot.models import Bot, Chat, Meeting, User

router = APIRouter(prefix="/api/meetings", tags=["meetings"])
bot_router = APIRouter(prefix="/api/bots", tags=["meetings"])


class MeetingOut(BaseModel):
    """A meeting as listed to a viewer.

    ``can_manage`` is true only for whoever registered it.
    """

    id: int
    bot_id: int
    bot_name: str
    owner_id: int
    owner_name: str
    can_manage: bool
    chat_id: int
    chat_kind: str
    chat_title: str
    platform: str
    platform_label: str
    invite_url: str
    meeting_no: str
    note: str
    topic: str
    status: str
    starts_at: datetime
    ends_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    minute_token: str
    attempts: int
    last_error: str
    minutes_attachment_id: int | None
    registered_at: datetime


class MeetingPatch(BaseModel):
    """Editable fields and status changes; ``retry`` re-arms a failed or cancelled meeting."""

    topic: str | None = None
    retry: bool = False
    cancelled: bool = False


def _out(session: Session, m: Meeting, viewer: User) -> MeetingOut:
    bot = session.get(Bot, m.bot_id)
    chat = session.get(Chat, m.chat_id)
    owner = session.get(User, m.owner_id)
    title = chat.title if chat and chat.kind == "group" else (bot.name if bot else "")
    return MeetingOut(
        id=m.id,
        bot_id=m.bot_id,
        bot_name=bot.name if bot else "",
        owner_id=m.owner_id,
        owner_name=owner.display_name if owner else "",
        can_manage=m.owner_id == viewer.id,
        chat_id=m.chat_id,
        chat_kind=chat.kind if chat else "dm",
        chat_title=title,
        platform=m.platform,
        platform_label=PLATFORM_LABELS.get(m.platform, m.platform),
        invite_url=m.invite_url,
        meeting_no=m.meeting_no,
        note=m.note,
        topic=m.topic,
        status=m.status,
        starts_at=m.starts_at,
        ends_at=m.ends_at,
        started_at=m.started_at,
        ended_at=m.ended_at,
        minute_token=m.minute_token,
        attempts=m.attempts,
        last_error=m.last_error,
        minutes_attachment_id=m.minutes_attachment_id,
        registered_at=m.registered_at,
    )


def _owned(session: Session, meeting_id: int, user: User) -> Meeting:
    meeting = session.get(Meeting, meeting_id)
    if meeting is None or meeting.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "meeting_not_found")
    return meeting


@router.get("")
def list_meetings(session: SessionDep, user: CurrentUser) -> list[MeetingOut]:
    """Lists the meetings the caller can see across bots, newest first.

    Own registrations, plus everything on the caller's own bots and anything
    delivering to a chat the caller belongs to — the same meetings each bot's
    page shows, merged for the calendar.
    """
    from team_bot.models import Bot, ChatMember

    my_bots = select(Bot.id).where(Bot.owner_id == user.id)
    my_chats = select(ChatMember.chat_id).where(ChatMember.user_id == user.id)
    rows = session.scalars(
        select(Meeting)
        .where(
            or_(
                Meeting.owner_id == user.id,
                Meeting.bot_id.in_(my_bots),
                Meeting.chat_id.in_(my_chats),
            )
        )
        .order_by(Meeting.id.desc())
    )
    return [_out(session, m, user) for m in rows]


@router.patch("/{meeting_id}")
def update_meeting(
    meeting_id: int,
    body: MeetingPatch,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
) -> MeetingOut:
    """Updates topic, cancels polling or re-arms a failed/cancelled meeting."""
    meeting = _owned(session, meeting_id, user)
    if body.topic is not None:
        meeting.topic = body.topic.strip()[:300]
    if body.cancelled or body.retry:
        if meeting.platform != "feishu":
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "meeting_unsupported_platform"
            )
        if body.cancelled and meeting.status == "pending":
            meeting.status = "cancelled"
        elif body.retry and meeting.status in ("failed", "cancelled"):
            meeting.status = "pending"
            meeting.last_error = ""
            meeting.attempts = 0
    session.commit()
    request.app.state.meeting_scheduler.sync(meeting)
    return _out(session, meeting, user)


@router.delete("/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meeting(
    meeting_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> Response:
    """Deletes a meeting record."""
    meeting = _owned(session, meeting_id, user)
    session.delete(meeting)
    session.commit()
    request.app.state.meeting_scheduler.remove(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{meeting_id}/check")
async def check_now(
    meeting_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> MeetingOut:
    """Runs one poll cycle now instead of waiting for the timer."""
    meeting = _owned(session, meeting_id, user)
    if meeting.status != "pending":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "meeting_not_pending")
    await check_meeting(request.app.state, meeting_id)
    session.expire_all()
    return _out(session, session.get(Meeting, meeting_id), user)


@bot_router.get("/{bot_id}/meetings")
def bot_meetings(bot_id: int, session: SessionDep, user: CurrentUser) -> list[MeetingOut]:
    """Lists a bot's meetings the caller may see, newest first.

    The bot's owner sees every meeting; others see the ones they registered
    or that deliver to a chat they belong to.
    """
    from team_bot.models import ChatMember

    bot = session.get(Bot, bot_id)
    if bot is None or not can_view_bot(bot, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "bot_not_found")
    query = select(Meeting).where(Meeting.bot_id == bot_id).order_by(Meeting.id.desc())
    if bot.owner_id != user.id:
        my_chats = select(ChatMember.chat_id).where(ChatMember.user_id == user.id)
        query = query.where(or_(Meeting.owner_id == user.id, Meeting.chat_id.in_(my_chats)))
    return [_out(session, m, user) for m in session.scalars(query)]
