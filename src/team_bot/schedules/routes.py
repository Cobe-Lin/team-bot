"""CRUD for scheduled tasks, plus run-now and natural-language parsing."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.bots.service import can_use_bot, can_view_bot
from team_bot.chats.service import get_membership, open_dm
from team_bot.models import Bot, Chat, ChatMember, Schedule, User
from team_bot.schedules import service as schedule_service
from team_bot.schedules.service import (
    ParseError,
    make_trigger,
    next_run,
    parse_description,
    run_schedule,
)

router = APIRouter(prefix="/api/schedules", tags=["schedules"])
bot_router = APIRouter(prefix="/api/bots", tags=["schedules"])

Cron = Annotated[str, Field(min_length=9, max_length=100)]
Zone = Annotated[str, Field(min_length=1, max_length=64)]
Instruction = Annotated[str, Field(min_length=1, max_length=8000)]


class ScheduleIn(BaseModel):
    """A new task. ``chat_id`` null delivers to the owner's DM with the bot."""

    bot_id: int
    chat_id: int | None = None
    description: Annotated[str, Field(max_length=2000)] = ""
    cron: Cron
    timezone: Zone = "UTC"
    instruction: Instruction
    enabled: bool = True


class SchedulePatch(BaseModel):
    """Editable fields of a task."""

    description: Annotated[str, Field(max_length=2000)] | None = None
    cron: Cron | None = None
    timezone: Zone | None = None
    instruction: Instruction | None = None
    enabled: bool | None = None


class ParseIn(BaseModel):
    """A plain-language description to turn into a schedule."""

    text: Annotated[str, Field(min_length=1, max_length=2000)]
    timezone: Zone = "UTC"


class ParseOut(BaseModel):
    """The model's proposal, for the user to confirm or edit."""

    cron: str
    timezone: str
    instruction: str
    next_run_at: datetime | None


class ScheduleOut(BaseModel):
    """A task as listed to a viewer.

    ``owner_name`` is who assigned it; ``chat_*`` is where each run's output
    goes. ``can_manage`` is true only for the assigner.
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
    project_id: int | None
    description: str
    cron: str
    timezone: str
    instruction: str
    enabled: bool
    last_run_at: datetime | None
    last_status: str | None
    next_run_at: datetime | None
    created_at: datetime


def _out(session: Session, s: Schedule, viewer: User) -> ScheduleOut:
    bot = session.get(Bot, s.bot_id)
    chat = session.get(Chat, s.chat_id)
    owner = session.get(User, s.owner_id)
    title = chat.title if chat and chat.kind == "group" else (bot.name if bot else "")
    return ScheduleOut(
        id=s.id,
        bot_id=s.bot_id,
        bot_name=bot.name if bot else "",
        owner_id=s.owner_id,
        owner_name=owner.display_name if owner else "",
        can_manage=s.owner_id == viewer.id,
        chat_id=s.chat_id,
        chat_kind=chat.kind if chat else "dm",
        chat_title=title,
        project_id=s.project_id,
        description=s.description,
        cron=s.cron,
        timezone=s.timezone,
        instruction=s.instruction,
        enabled=s.enabled,
        last_run_at=s.last_run_at,
        last_status=s.last_status,
        next_run_at=next_run(s.cron, s.timezone) if s.enabled else None,
        created_at=s.created_at,
    )


def _validate(cron: str, timezone: str) -> None:
    try:
        make_trigger(cron, timezone)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_cron") from exc


def _owned(session: Session, schedule_id: int, user: User) -> Schedule:
    schedule = session.get(Schedule, schedule_id)
    if schedule is None or schedule.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "schedule_not_found")
    return schedule


def _target(session: Session, body: ScheduleIn, user: User) -> Chat:
    bot = session.get(Bot, body.bot_id)
    if bot is None or not can_use_bot(bot, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "bot_not_found")
    if body.chat_id is None:
        return open_dm(session, user.id, bot.id)
    chat = session.get(Chat, body.chat_id)
    if chat is None or get_membership(session, chat.id, user.id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "chat_not_found")
    in_chat = session.scalar(
        select(ChatMember.id).where(ChatMember.chat_id == chat.id, ChatMember.bot_id == bot.id)
    )
    if in_chat is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "bot_not_in_chat")
    return chat


@router.get("")
def list_schedules(session: SessionDep, user: CurrentUser) -> list[ScheduleOut]:
    """Lists the caller's tasks, newest first."""
    rows = session.scalars(
        select(Schedule).where(Schedule.owner_id == user.id).order_by(Schedule.id.desc())
    )
    return [_out(session, s, user) for s in rows]


@router.post("/parse")
async def parse(body: ParseIn, request: Request, user: CurrentUser) -> ParseOut:
    """Turns a plain-language description into cron, time zone and instruction."""
    try:
        if parse_description is schedule_service.parse_description:
            result = await parse_description(
                request.app.state, body.text, body.timezone, user_id=user.id
            )
        else:
            result = await parse_description(request.app.state, body.text, body.timezone)
    except ParseError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "schedule_parse_failed") from exc
    return ParseOut(**result, next_run_at=next_run(result["cron"], result["timezone"]))


@router.post("", status_code=status.HTTP_201_CREATED)
def create_schedule(
    body: ScheduleIn, request: Request, session: SessionDep, user: CurrentUser
) -> ScheduleOut:
    """Creates a task delivering to a DM or a group chat the bot belongs to."""
    _validate(body.cron, body.timezone)
    chat = _target(session, body, user)
    schedule = Schedule(
        owner_id=user.id,
        bot_id=body.bot_id,
        chat_id=chat.id,
        project_id=chat.project_id,
        description=body.description,
        cron=body.cron.strip(),
        timezone=body.timezone,
        instruction=body.instruction.strip(),
        enabled=body.enabled,
    )
    session.add(schedule)
    session.commit()
    request.app.state.scheduler.sync(schedule)
    return _out(session, schedule, user)


@router.patch("/{schedule_id}")
def update_schedule(
    schedule_id: int, body: SchedulePatch, request: Request, session: SessionDep, user: CurrentUser
) -> ScheduleOut:
    """Edits a task and reschedules it."""
    schedule = _owned(session, schedule_id, user)
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(schedule, field, value.strip() if isinstance(value, str) else value)
    _validate(schedule.cron, schedule.timezone)
    session.commit()
    request.app.state.scheduler.sync(schedule)
    return _out(session, schedule, user)


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_schedule(
    schedule_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> Response:
    """Deletes a task."""
    schedule = _owned(session, schedule_id, user)
    session.delete(schedule)
    session.commit()
    request.app.state.scheduler.remove(schedule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{schedule_id}/run")
def run_now(
    schedule_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> ScheduleOut:
    """Runs a task immediately, regardless of its cron or enabled flag."""
    schedule = _owned(session, schedule_id, user)
    run_schedule(request.app.state, schedule.id)
    session.refresh(schedule)
    return _out(session, schedule, user)


@bot_router.get("/{bot_id}/schedules")
def bot_schedules(bot_id: int, session: SessionDep, user: CurrentUser) -> list[ScheduleOut]:
    """Lists a bot's tasks the caller may see, newest first.

    The bot's owner sees every task; others see tasks they assigned or that
    deliver to a chat they belong to.
    """
    bot = session.get(Bot, bot_id)
    if bot is None or not can_view_bot(bot, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "bot_not_found")
    query = select(Schedule).where(Schedule.bot_id == bot_id).order_by(Schedule.id.desc())
    if bot.owner_id != user.id:
        my_chats = select(ChatMember.chat_id).where(ChatMember.user_id == user.id)
        query = query.where(or_(Schedule.owner_id == user.id, Schedule.chat_id.in_(my_chats)))
    return [_out(session, s, user) for s in session.scalars(query)]
