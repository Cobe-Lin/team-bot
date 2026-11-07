"""Draft cards posted by preset bots, confirmed or discarded by humans."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.bots.routes import BotIn, create_bot
from team_bot.chats.service import broadcast_update, get_membership, message_dict
from team_bot.models import Message, Spec, User
from team_bot.specs.routes import SpecIn, SpecPatch, can_read_spec, create_spec, update_spec

router = APIRouter(prefix="/api/drafts", tags=["drafts"])


class BotDraft(BaseModel):
    """Bot fields a preset bot may propose."""

    name: Annotated[str, Field(min_length=1, max_length=64)]
    description: Annotated[str, Field(max_length=20_000)] = ""
    harness: str = "claude"
    model: Annotated[str, Field(max_length=64)] | None = None
    effort: Annotated[str, Field(max_length=32)] | None = None
    spec_ids: list[int] = Field(default_factory=list)


class SpecDraft(BaseModel):
    """Spec fields a preset bot may propose."""

    title: Annotated[str, Field(min_length=1, max_length=120)]
    category: Annotated[str, Field(min_length=1, max_length=40)]
    description: Annotated[str, Field(max_length=500)] = ""
    content: Annotated[str, Field(min_length=1, max_length=100_000)]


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
def confirm(
    message_id: int, body: ConfirmIn, request: Request, session: SessionDep, user: CurrentUser
) -> dict:
    """Creates the drafted bot or spec as the confirming user."""
    msg = _pending_draft(session, message_id, user)
    data = {**msg.meta.get("data", {}), **(body.data or {})}
    try:
        if msg.meta.get("draft_type") == "bot":
            draft = BotDraft.model_validate(data)
            readable = [
                i for i in draft.spec_ids if (s := session.get(Spec, i)) and can_read_spec(s, user)
            ]
            fields = draft.model_dump() | {"spec_ids": readable, "visibility": body.visibility}
            result = create_bot(BotIn(**fields), request, session, user)
        else:
            draft = SpecDraft.model_validate(data)
            spec_id = msg.meta.get("spec_id")
            if spec_id:
                result = update_spec(spec_id, SpecPatch(**draft.model_dump()), session, user)
            else:
                fields = draft.model_dump() | {"visibility": body.visibility}
                result = create_spec(SpecIn(**fields), session, user)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_draft") from exc
    session.refresh(msg)
    return _settle(request, session, msg, user, status="confirmed", result_id=result.id, data=data)


@router.post("/{message_id}/discard")
def discard(message_id: int, request: Request, session: SessionDep, user: CurrentUser) -> dict:
    """Marks a draft as discarded."""
    msg = _pending_draft(session, message_id, user)
    return _settle(request, session, msg, user, status="discarded")
