"""Draft cards posted by preset bots, confirmed or discarded by humans."""

import shutil
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.bots.routes import BotIn, BotPatch, create_bot, update_bot
from team_bot.chats.service import broadcast_update, get_membership, message_dict
from team_bot.extensions import compat, store
from team_bot.extensions.routes import MetaIn, create_from_dir, install_source
from team_bot.extensions.service import can_read_extension
from team_bot.models import Bot, Extension, Message, User
from team_bot.schedules.routes import ScheduleIn, create_schedule
from team_bot.schedules.service import make_trigger

router = APIRouter(prefix="/api/drafts", tags=["drafts"])


class ScheduleDraft(BaseModel):
    """A scheduled task proposed together with the bot.

    It is created on confirm and delivers to the confirming user's DM with
    the bot.
    """

    description: Annotated[str, Field(max_length=2000)] = ""
    cron: Annotated[str, Field(min_length=9, max_length=100)]
    timezone: Annotated[str, Field(min_length=1, max_length=64)] = "Asia/Shanghai"
    instruction: Annotated[str, Field(min_length=1, max_length=8000)]

    @field_validator("cron")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _valid_trigger(self) -> "ScheduleDraft":
        try:
            make_trigger(self.cron, self.timezone)
        except ValueError as exc:
            raise ValueError(f"无效的定时规则：{self.cron}（{self.timezone}）") from exc
        return self


class BotDraft(BaseModel):
    """Bot fields a preset bot may propose.

    With ``bot_id`` the draft updates that bot instead of creating one, and
    ``None`` fields keep the bot's current values.
    """

    bot_id: int | None = None
    name: Annotated[str, Field(min_length=1, max_length=64)]
    description: Annotated[str, Field(max_length=20_000)] = ""
    harness: str | None = None
    model: Annotated[str, Field(max_length=64)] | None = None
    effort: Annotated[str, Field(max_length=32)] | None = None
    extension_ids: list[int] | None = None
    schedules: Annotated[list[ScheduleDraft], Field(max_length=20)] | None = None


class ExtensionDraft(MetaIn):
    """A skill or plugin the Skill Bot proposes to add.

    ``mode`` ``install`` downloads the pinned GitHub or npm ``source``;
    ``create`` takes the folder the bot staged under ``staged``.
    """

    mode: Literal["install", "create"]
    source: str | None = None
    staged: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None
    kind: str | None = None
    name: str | None = None


class ConfirmIn(BaseModel):
    """Optional edits the human made to the draft before confirming."""

    data: dict | None = None
    visibility: Literal["private", "public"] = "private"


def _pending_draft(session: Session, message_id: int, user: User) -> Message:
    msg = session.get(Message, message_id)
    if msg is None or msg.kind != "draft" or get_membership(session, msg.chat_id, user.id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "draft_not_found")
    if msg.meta.get("status") != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "draft_not_pending")
    return msg


def _settle(request: Request, session: Session, msg: Message, user: User, **fields) -> dict:
    msg.meta = {**msg.meta, **fields, "decided_by": user.display_name}
    session.commit()
    broadcast_update(session, request.app.state.hub, msg)
    return message_dict(session, msg)


@router.post("/{message_id}/confirm")
async def confirm(
    message_id: int, body: ConfirmIn, request: Request, session: SessionDep, user: CurrentUser
) -> dict:
    """Applies a draft card: a bot (with its schedules) or a skill or plugin.

    For bot drafts, schedules are validated with the rest of the draft before anything is
    written, and deliver to the confirming user's DM with the bot.
    """
    msg = _pending_draft(session, message_id, user)
    if msg.meta.get("draft_type") == "extension":
        return await _confirm_extension(msg, body, request, session, user)
    data = {**msg.meta.get("data", {}), **(body.data or {})}
    try:
        if msg.meta.get("draft_type") != "bot":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_draft")
        draft = BotDraft.model_validate(data)
        harness = draft.harness
        if harness is None and draft.bot_id is not None:
            target = session.get(Bot, draft.bot_id)
            harness = target.harness if target else None
        harness = harness or "claude"
        # Plugins the harness cannot load are dropped rather than failing the card.
        readable = [
            i
            for i in draft.extension_ids or []
            if (e := session.get(Extension, i))
            and can_read_extension(e, user)
            and compat.compatible(e.kind, e.components, harness)
        ]
        if draft.bot_id is not None:
            result = _apply_update(draft, readable, request, session, user)
        else:
            fields = draft.model_dump(exclude={"bot_id", "schedules"}) | {
                "harness": draft.harness or "claude",
                "extension_ids": readable,
                "visibility": body.visibility,
            }
            result = create_bot(BotIn(**fields), request, session, user)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_draft") from exc
    created = [
        create_schedule(ScheduleIn(bot_id=result.id, **s.model_dump()), request, session, user).id
        for s in draft.schedules or []
    ]
    session.refresh(msg)
    return _settle(
        request,
        session,
        msg,
        user,
        status="confirmed",
        result_id=result.id,
        schedule_ids=created,
        data=data,
    )


def _apply_update(
    draft: BotDraft, readable: list[int], request: Request, session: Session, user: User
):
    """Patches the drafted bot; unset draft fields keep the bot's values."""
    bot = session.get(Bot, draft.bot_id)
    if bot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "bot_not_found")
    fields = {"name": draft.name, "description": draft.description}
    for name in ("harness", "model", "effort"):
        if getattr(draft, name):
            fields[name] = getattr(draft, name)
    if draft.extension_ids is not None:
        fields["extension_ids"] = readable
    return update_bot(draft.bot_id, BotPatch(**fields), request, session, user)


def _staged_dir(request: Request, draft: ExtensionDraft):
    from team_bot.tools.registry import drafts_root

    return drafts_root(request.app.state.settings.home) / (draft.staged or "")


async def _confirm_extension(
    msg: Message, body: ConfirmIn, request: Request, session: Session, user: User
) -> dict:
    """Installs or creates the drafted skill or plugin, owned by the confirmer.

    Only market metadata (category, visibility) may be changed on the card;
    what gets installed is fixed by the bot's draft.
    """
    data = dict(msg.meta.get("data", {}))
    edits = body.data or {}
    if edits.get("category"):
        data["category"] = edits["category"]
    data["visibility"] = body.visibility
    try:
        draft = ExtensionDraft.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_draft") from exc
    meta = MetaIn(category=draft.category, visibility=draft.visibility)
    if draft.mode == "install":
        if not draft.source:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_draft")
        try:
            ext, notes = await install_source(request.app.state, session, user, draft.source, meta)
        except store.ExtensionError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    else:
        staged = _staged_dir(request, draft)
        if not draft.staged or not staged.is_dir():
            raise HTTPException(status.HTTP_410_GONE, "draft_files_missing")
        try:
            ext, notes = create_from_dir(
                session, request.app.state.settings.home, staged, user, meta, "bot"
            )
        finally:
            shutil.rmtree(staged, ignore_errors=True)
    session.refresh(msg)
    return _settle(
        request,
        session,
        msg,
        user,
        status="confirmed",
        result_id=ext.id,
        data={**data, "installed_notes": notes},
    )


@router.post("/{message_id}/discard")
def discard(message_id: int, request: Request, session: SessionDep, user: CurrentUser) -> dict:
    """Marks a draft as discarded and drops files staged for it."""
    msg = _pending_draft(session, message_id, user)
    if msg.meta.get("draft_type") == "extension" and msg.meta.get("data", {}).get("staged"):
        try:
            draft = ExtensionDraft.model_validate(msg.meta["data"])
            shutil.rmtree(_staged_dir(request, draft), ignore_errors=True)
        except ValidationError:
            pass
    return _settle(request, session, msg, user, status="discarded")
