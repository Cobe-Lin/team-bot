"""Bot market API."""

import base64
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.bots import avatar as avatars
from team_bot.bots.presets import BACKGROUND_KINDS, apply_bot_preset, is_background
from team_bot.bots.service import (
    can_use_bot,
    can_view_bot,
    export_bot,
    fork_bot,
    get_smtp,
    set_api_key,
    set_extensions,
    set_smtp,
)
from team_bot.danger.rules import RULES_BY_ID, catalog
from team_bot.envvars.service import clean_group
from team_bot.extensions import compat
from team_bot.extensions.service import can_read_extension, mounted
from team_bot.instance.settings import get_setting
from team_bot.models import Bot, BotEnvBinding, EnvVar, Extension, HarnessAccount, User
from team_bot.presets import load_presets, preset_avatar

router = APIRouter(prefix="/api/bots", tags=["bots"])

Visibility = Literal["private", "public"]


class ExtraRule(BaseModel):
    """A bot-specific danger rule."""

    label: str = Field(default="", max_length=60)
    kind: Literal["shell", "path", "mcp"]
    pattern: str = Field(min_length=1, max_length=300)


class DangerConfig(BaseModel):
    """Per-bot danger overrides."""

    disabled: list[str] = Field(default_factory=list)
    extra: list[ExtraRule] = Field(default_factory=list, max_length=50)

    @field_validator("disabled")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        unknown = [r for r in v if r not in RULES_BY_ID]
        if unknown:
            raise ValueError(f"unknown rules: {unknown}")
        return sorted(set(v))


class SmtpIn(BaseModel):
    """Bot SMTP settings. Omit ``password`` to keep the stored one."""

    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=587, ge=1, le=65535)
    user: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, max_length=500)
    starttls: bool = True
    ssl: bool = False


class BotIn(BaseModel):
    """Create request."""

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=20_000)
    harness: str = "claude"
    model: str | None = Field(default=None, max_length=64)
    effort: str | None = Field(default=None, max_length=32)
    extension_ids: list[int] = Field(default_factory=list)
    env_var_ids: list[int] = Field(default_factory=list)
    env_groups: list[str] = Field(default_factory=list, max_length=50)
    visibility: Visibility = "private"
    allow_reference: bool = False
    allow_edit: bool = False
    email: EmailStr | None = None
    api_key: str | None = Field(default=None, max_length=500)
    account_id: int | None = None
    smtp: SmtpIn | None = None
    danger_config: DangerConfig = Field(default_factory=DangerConfig)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class BotPatch(BaseModel):
    """Partial update. ``api_key=""`` clears it; ``smtp_clear`` removes SMTP."""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=20_000)
    harness: str | None = None
    model: str | None = Field(default=None, max_length=64)
    effort: str | None = Field(default=None, max_length=32)
    extension_ids: list[int] | None = None
    env_var_ids: list[int] | None = None
    env_groups: list[str] | None = Field(default=None, max_length=50)
    visibility: Visibility | None = None
    allow_reference: bool | None = None
    allow_edit: bool | None = None
    email: EmailStr | Literal[""] | None = None
    api_key: str | None = Field(default=None, max_length=500)
    account_id: int | None = None
    smtp: SmtpIn | None = None
    smtp_clear: bool = False
    danger_config: DangerConfig | None = None


class ExtensionRef(BaseModel):
    """A mounted skill or plugin as listed on a bot."""

    id: int
    kind: str
    name: str
    title: str


class SmtpOut(BaseModel):
    """SMTP settings without the password."""

    host: str
    port: int
    user: str | None
    starttls: bool
    ssl: bool
    has_password: bool


class BotOut(BaseModel):
    """A bot as seen by the requesting user.

    Owner-only fields are ``None`` for others.
    """

    id: int
    owner_id: int | None
    owner_name: str | None
    name: str
    description: str
    harness: str
    model: str | None
    effort: str | None
    account_id: int | None
    visibility: str
    allow_reference: bool
    allow_edit: bool
    forked_from_id: int | None
    system_kind: str | None
    is_owner: bool
    can_edit: bool
    can_use: bool
    avatar_url: str
    extensions: list[ExtensionRef]
    danger_config: dict
    env_var_ids: list[int] | None = None
    env_groups: list[str] | None = None
    has_api_key: bool | None = None
    email: str | None = None
    smtp: SmtpOut | None = None
    created_at: datetime
    updated_at: datetime


def avatar_url(bot: Bot) -> str:
    """Returns the cache-busted avatar URL."""
    # A shipped preset avatar gets its own version, so browsers drop a cached identicon.
    preset = not bot.avatar_file and _preset_avatar(bot)
    return f"/api/bots/{bot.id}/avatar?v={bot.avatar_version}{'p' if preset else ''}"


def _preset_avatar(bot: Bot) -> Path | None:
    """The default avatar shipped for a system bot, if any."""
    return preset_avatar("bots", bot.system_kind) if bot.system_kind else None


def bot_out(request: Request, session: Session, bot: Bot, user: User) -> BotOut:
    """Serializes ``bot`` for ``user``."""
    owner = session.get(User, bot.owner_id) if bot.owner_id else None
    is_owner = bot.owner_id == user.id
    out = BotOut(
        id=bot.id,
        owner_id=bot.owner_id,
        owner_name=owner.display_name if owner else None,
        name=bot.name,
        description=bot.description,
        harness=bot.harness,
        model=bot.model,
        effort=bot.effort,
        account_id=bot.account_id,
        visibility=bot.visibility,
        allow_reference=bot.allow_reference,
        allow_edit=bot.allow_edit,
        forked_from_id=bot.forked_from_id,
        system_kind=bot.system_kind,
        is_owner=is_owner,
        can_edit=can_edit_bot(bot, user),
        can_use=can_use_bot(bot, user),
        avatar_url=avatar_url(bot),
        extensions=[
            ExtensionRef(id=e.id, kind=e.kind, name=e.name, title=e.title)
            for e in mounted(session, bot)
        ],
        danger_config=bot.danger_config or {},
        created_at=bot.created_at,
        updated_at=bot.updated_at,
    )
    if is_owner:
        smtp = get_smtp(request.app.state.cipher, bot)
        out.env_var_ids = bot.env_var_ids
        out.env_groups = bot.env_groups or []
        out.has_api_key = bot.encrypted_api_key is not None
        out.email = bot.email
        if smtp:
            out.smtp = SmtpOut(
                **{k: smtp.get(k) for k in ("host", "port", "user", "starttls", "ssl")},
                has_password=bool(smtp.get("password")),
            )
    return out


def _get_visible(session: Session, bot_id: int, user: User) -> Bot:
    bot = session.get(Bot, bot_id)
    if bot is None or not can_view_bot(bot, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="bot_not_found")
    return bot


def can_edit_bot(bot: Bot, user: User) -> bool:
    """Who may edit ``bot``.

    Owners edit their bots, admins the preset system bots, and anyone the
    shared fields of a public bot whose owner allows editing.
    """
    if bot.owner_id == user.id:
        return True
    if bot.system_kind is not None:
        return user.is_admin
    return bot.visibility == "public" and bot.allow_edit


# Fields an admin may change on a system bot. Secrets, email and sharing do not
# apply to shared presets.
_SYSTEM_FIELDS = {
    "name",
    "description",
    "extension_ids",
    "danger_config",
    "harness",
    "model",
    "effort",
    "account_id",
}

# Fields other users may change on a public bot that allows editing. The
# owner's credentials, env vars, mail identity, danger rules and sharing stay
# with the owner.
_SHARED_FIELDS = {
    "name",
    "description",
    "extension_ids",
    "harness",
    "model",
    "effort",
    "account_id",
}

# A background system bot only has a runtime: no persona, mounts or rules.
_BACKGROUND_FIELDS = {"name", "harness", "model", "effort", "account_id"}


def _get_editable(session: Session, bot_id: int, user: User) -> Bot:
    bot = _get_visible(session, bot_id, user)
    if not can_edit_bot(bot, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    return bot


def _get_owned(session: Session, bot_id: int, user: User) -> Bot:
    bot = _get_visible(session, bot_id, user)
    if bot.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    return bot


def _check_harness(request: Request, name: str) -> None:
    if request.app.state.harnesses.get(name) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="unknown_harness")


def _check_account(session: Session, account_id: int | None, harness: str) -> None:
    if account_id is None:
        return
    account = session.get(HarnessAccount, account_id)
    if account is None or account.harness != harness:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="account_not_found")


def _check_extensions(session: Session, ids: list[int], user: User) -> None:
    for eid in ids:
        ext = session.get(Extension, eid)
        if ext is None or not can_read_extension(ext, user):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="extension_not_found")


def _check_compat(session: Session, ids: list[int], harness: str) -> None:
    """Rejects plugins the bot's harness cannot load."""
    bad = [
        ext.name
        for eid in ids
        if (ext := session.get(Extension, eid)) is not None
        and not compat.compatible(ext.kind, ext.components, harness)
    ]
    if bad:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"extension_incompatible: {', '.join(bad)}",
        )


def _set_env(session: Session, bot: Bot, ids: list[int], user: User) -> None:
    for vid in ids:
        var = session.get(EnvVar, vid)
        if var is None or var.owner_id != user.id or var.project_id is not None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="env_var_not_found")
    bot.env_bindings = [BotEnvBinding(env_var_id=v) for v in dict.fromkeys(ids)]


def _set_env_groups(session: Session, bot: Bot, names: list[str], user: User) -> None:
    """Binds whole user-scope groups; each new one must hold some of the user's variables."""
    wanted = list(dict.fromkeys(clean_group(n) for n in names if clean_group(n)))
    known = set(
        session.scalars(
            select(EnvVar.group_name).where(
                EnvVar.owner_id == user.id,
                EnvVar.project_id.is_(None),
                EnvVar.group_name.in_(wanted),
            )
        )
    )
    # A bound group whose variables were all deleted may stay bound; it picks
    # them up again if the group is refilled.
    if set(wanted) - known - set(bot.env_groups or []):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="env_group_not_found")
    bot.env_groups = wanted


def _apply_smtp(request: Request, bot: Bot, smtp: SmtpIn) -> None:
    cipher = request.app.state.cipher
    data = smtp.model_dump()
    if data["password"] is None:
        data["password"] = (get_smtp(cipher, bot) or {}).get("password")
    set_smtp(cipher, bot, data)


@router.get("/danger-rules")
def danger_rules(_: CurrentUser) -> list[dict]:
    """Lists the built-in danger rules."""
    return catalog()


@router.get("", response_model=list[BotOut])
def list_bots(
    request: Request,
    session: SessionDep,
    user: CurrentUser,
    scope: Annotated[Literal["all", "mine", "market", "usable"], Query()] = "all",
    q: str | None = None,
) -> list[BotOut]:
    """Lists bots: ``mine``, the public ``market``, ``usable`` in chats, or ``all``."""
    stmt = select(Bot)
    mine = Bot.owner_id == user.id
    public = Bot.visibility == "public"
    chat_bot = or_(Bot.system_kind.is_(None), Bot.system_kind.not_in(BACKGROUND_KINDS))
    system = Bot.system_kind.is_not(None) & chat_bot
    if scope == "mine":
        stmt = stmt.where(mine)
    elif scope == "market":
        # Admins also see the background system bots there, to set their runtime.
        stmt = stmt.where(or_(public, Bot.system_kind.is_not(None) if user.is_admin else system))
    elif scope == "usable":
        stmt = stmt.where(or_(mine, system, public & Bot.allow_reference))
    elif user.is_admin:
        # Admins also see the background system bots to set their runtime.
        stmt = stmt.where(or_(mine, public, Bot.system_kind.is_not(None)))
    else:
        stmt = stmt.where(or_(mine, public, system))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Bot.name.ilike(like), Bot.description.ilike(like)))
    stmt = stmt.order_by(Bot.system_kind.is_(None), Bot.updated_at.desc())
    return [bot_out(request, session, b, user) for b in session.scalars(stmt)]


@router.post("", response_model=BotOut, status_code=status.HTTP_201_CREATED)
def create_bot(body: BotIn, request: Request, session: SessionDep, user: CurrentUser) -> BotOut:
    """Creates a bot owned by the current user."""
    _check_harness(request, body.harness)
    _check_account(session, body.account_id, body.harness)
    _check_extensions(session, body.extension_ids, user)
    _check_compat(session, body.extension_ids, body.harness)
    bot = Bot(
        owner_id=user.id,
        name=body.name,
        description=body.description,
        harness=body.harness,
        model=body.model or None,
        effort=body.effort or None,
        account_id=body.account_id,
        visibility=body.visibility,
        allow_reference=body.allow_reference,
        allow_edit=body.allow_edit and body.visibility == "public",
        email=body.email,
        danger_config=body.danger_config.model_dump(),
    )
    session.add(bot)
    session.flush()
    set_extensions(bot, body.extension_ids)
    _set_env(session, bot, body.env_var_ids, user)
    _set_env_groups(session, bot, body.env_groups, user)
    set_api_key(request.app.state.cipher, bot, body.api_key)
    if body.smtp:
        _apply_smtp(request, bot, body.smtp)
    session.commit()
    return bot_out(request, session, bot, user)


@router.post("/import", response_model=BotOut, status_code=status.HTTP_201_CREATED)
def import_bot(data: dict, request: Request, session: SessionDep, user: CurrentUser) -> BotOut:
    """Creates a private bot from an export JSON.

    Skills and plugins listed by name are mounted when the user can already see
    one with the same kind and name (their own first); files are not imported.
    """
    if data.get("team_bot_export") not in (1, 2) or not isinstance(data.get("bot"), dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_export")
    src = data["bot"]
    try:
        body = BotIn(
            name=src.get("name", ""),
            description=src.get("description", ""),
            harness=src.get("harness", "claude"),
            model=src.get("model"),
            effort=src.get("effort"),
            danger_config=src.get("danger_config") or {},
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_export") from exc
    if request.app.state.harnesses.get(body.harness) is None:
        body.harness = "claude"
    ext_ids = []
    for e in data.get("extensions") or []:
        if not isinstance(e, dict) or not e.get("name"):
            continue
        match = session.scalar(
            select(Extension)
            .where(
                Extension.kind == str(e.get("kind") or "skill"),
                Extension.name == str(e["name"]),
                or_(Extension.owner_id == user.id, Extension.visibility == "public"),
            )
            .order_by(Extension.owner_id.is_(None), Extension.owner_id != user.id)
            .limit(1)
        )
        if match:
            ext_ids.append(match.id)
    bot = Bot(
        owner_id=user.id,
        name=body.name,
        description=body.description,
        harness=body.harness,
        model=body.model,
        effort=body.effort,
        danger_config=body.danger_config.model_dump(),
    )
    session.add(bot)
    session.flush()
    set_extensions(bot, ext_ids)
    session.commit()
    return bot_out(request, session, bot, user)


@router.get("/{bot_id}", response_model=BotOut)
def get_bot(bot_id: int, request: Request, session: SessionDep, user: CurrentUser) -> BotOut:
    """Returns one bot."""
    return bot_out(request, session, _get_visible(session, bot_id, user), user)


@router.patch("/{bot_id}", response_model=BotOut)
def update_bot(
    bot_id: int, body: BotPatch, request: Request, session: SessionDep, user: CurrentUser
) -> BotOut:
    """Updates a bot the user owns, or a system bot's persona for admins."""
    bot = _get_editable(session, bot_id, user)
    fields = body.model_dump(exclude_unset=True)
    if bot.system_kind is not None or bot.owner_id != user.id:
        if bot.system_kind is None:
            allowed, code = _SHARED_FIELDS, "owner_only_fields"
        else:
            allowed = _BACKGROUND_FIELDS if is_background(bot) else _SYSTEM_FIELDS
            code = "system_bot_readonly"
        extra = sorted(set(fields) - allowed)
        if extra:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"{code}: {extra}")
        for eid in body.extension_ids or []:
            ext = session.get(Extension, eid)
            if ext is None or ext.visibility != "public":
                # Bots used by others may only mount extensions everyone can read.
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, detail="extension_not_public"
                )
    if "harness" in fields and body.harness:
        _check_harness(request, body.harness)
        bot.harness = body.harness
    if "account_id" in fields:
        _check_account(session, body.account_id, bot.harness)
        bot.account_id = body.account_id
    elif bot.account_id is not None:
        # An account belongs to one harness; switching engines drops it.
        account = session.get(HarnessAccount, bot.account_id)
        if account is None or account.harness != bot.harness:
            bot.account_id = None
    for name in ("name", "description", "visibility", "allow_reference", "allow_edit"):
        if fields.get(name) is not None:
            setattr(bot, name, fields[name].strip() if name == "name" else fields[name])
    if bot.visibility != "public":
        bot.allow_edit = False
    for name in ("model", "effort"):
        if name in fields:
            setattr(bot, name, fields[name] or None)
    if "email" in fields:
        bot.email = body.email or None
    if body.extension_ids is not None:
        _check_extensions(session, body.extension_ids, user)
        set_extensions(bot, body.extension_ids)
    if body.extension_ids is not None or "harness" in fields:
        _check_compat(session, [be.extension_id for be in bot.extensions], bot.harness)
    if body.env_var_ids is not None:
        _set_env(session, bot, body.env_var_ids, user)
    if body.env_groups is not None:
        _set_env_groups(session, bot, body.env_groups, user)
    if body.api_key is not None:
        set_api_key(request.app.state.cipher, bot, body.api_key.strip() or None)
    if body.smtp_clear:
        set_smtp(request.app.state.cipher, bot, None)
    elif body.smtp:
        _apply_smtp(request, bot, body.smtp)
    if body.danger_config is not None:
        bot.danger_config = body.danger_config.model_dump()
    session.commit()
    return bot_out(request, session, bot, user)


@router.post("/{bot_id}/reset", response_model=BotOut)
def reset_bot(bot_id: int, request: Request, session: SessionDep, user: CurrentUser) -> BotOut:
    """Restores a system bot's name and persona to the shipped preset (admins)."""
    bot = _get_editable(session, bot_id, user)
    preset = load_presets("bots").get(bot.system_kind or "")
    if preset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="preset_not_found")
    apply_bot_preset(bot, *preset)
    set_extensions(bot, [])
    bot.danger_config = {}
    session.commit()
    return bot_out(request, session, bot, user)


@router.delete("/{bot_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bot(bot_id: int, request: Request, session: SessionDep, user: CurrentUser) -> None:
    """Deletes a bot the user owns."""
    bot = _get_owned(session, bot_id, user)
    if bot.avatar_file:
        (request.app.state.settings.home / "avatars" / bot.avatar_file).unlink(missing_ok=True)
    avatars.pending_path(request.app.state.settings.home, bot.id).unlink(missing_ok=True)
    session.delete(bot)
    session.commit()


@router.post("/{bot_id}/fork", response_model=BotOut, status_code=status.HTTP_201_CREATED)
def fork(bot_id: int, request: Request, session: SessionDep, user: CurrentUser) -> BotOut:
    """Copies a visible bot into the user's own bots."""
    bot = _get_visible(session, bot_id, user)
    if is_background(bot):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="background_bot")
    copy = fork_bot(session, request.app.state.settings.home, bot, user)
    session.commit()
    return bot_out(request, session, copy, user)


@router.get("/{bot_id}/export")
def export(bot_id: int, session: SessionDep, user: CurrentUser) -> dict:
    """Exports a visible bot as JSON (no secrets, no env vars)."""
    return export_bot(session, _get_visible(session, bot_id, user))


@router.get("/{bot_id}/avatar", include_in_schema=False)
def get_avatar(bot_id: int, request: Request, session: SessionDep) -> Response:
    """Serves the avatar image (public, so ``<img>`` tags work)."""
    bot = session.get(Bot, bot_id)
    if bot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    headers = {"Cache-Control": "public, max-age=86400"}
    if bot.avatar_file:
        path = request.app.state.settings.home / "avatars" / bot.avatar_file
        if path.is_file():
            return FileResponse(path, headers=headers)
    if preset := _preset_avatar(bot):
        return FileResponse(preset, headers=headers)
    return Response(
        avatars.identicon_svg(f"bot-{bot.id}-{bot.name}"),
        media_type="image/svg+xml",
        headers=headers,
    )


def _store_avatar(request: Request, session: Session, bot: Bot, data: bytes, ext: str) -> None:
    bot.avatar_file = avatars.save_avatar(request.app.state.settings.home, bot.id, data, ext)
    bot.avatar_version += 1
    session.commit()


@router.post("/{bot_id}/avatar", response_model=BotOut)
async def upload_avatar(
    bot_id: int, file: UploadFile, request: Request, session: SessionDep, user: CurrentUser
) -> BotOut:
    """Replaces the avatar with an uploaded image (≤ 2 MB)."""
    bot = _get_editable(session, bot_id, user)
    data = await file.read(avatars.MAX_UPLOAD + 1)
    ext = avatars.sniff_ext(data)
    if len(data) > avatars.MAX_UPLOAD or ext is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_image")
    _store_avatar(request, session, bot, data, ext)
    return bot_out(request, session, bot, user)


class GenerateIn(BaseModel):
    """Optional extra guidance for the avatar prompt."""

    hint: str = Field(default="", max_length=300)


class AvatarPreview(BaseModel):
    """A generated avatar the user has not accepted yet."""

    preview: str


@router.post("/{bot_id}/avatar/generate", response_model=AvatarPreview)
async def generate_avatar(
    bot_id: int, body: GenerateIn, request: Request, session: SessionDep, user: CurrentUser
) -> AvatarPreview:
    """Generates a candidate avatar; it only replaces the current one via ``/avatar/apply``."""
    bot = _get_editable(session, bot_id, user)
    cipher, settings = request.app.state.cipher, request.app.state.settings
    base = get_setting(session, cipher, settings, "image_api_base")
    key = get_setting(session, cipher, settings, "image_api_key")
    if not base or not key:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="image_api_not_configured")
    model = get_setting(session, cipher, settings, "image_model")
    prompt = avatars.avatar_prompt(
        bot.name,
        bot.description,
        skills=[e.title or e.name for e in mounted(session, bot)],
        hint=body.hint,
        seed=f"bot-{bot.id}",
    )
    try:
        data = await request.app.state.image_generator(base, key, model, prompt)
    except Exception as exc:  # noqa: BLE001 - reported to the user
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="image_generation_failed") from exc
    if avatars.sniff_ext(data) is None:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="image_generation_failed")
    data = avatars.fit_subject(data)
    ext = avatars.sniff_ext(data) or "png"
    pending = avatars.pending_path(settings.home, bot.id)
    pending.parent.mkdir(parents=True, exist_ok=True)
    pending.write_bytes(data)
    mime = next(t for t, e in avatars.IMAGE_TYPES.items() if e == ext)
    return AvatarPreview(preview=f"data:{mime};base64,{base64.b64encode(data).decode()}")


@router.post("/{bot_id}/avatar/apply", response_model=BotOut)
def apply_avatar(bot_id: int, request: Request, session: SessionDep, user: CurrentUser) -> BotOut:
    """Makes the last generated candidate the bot's avatar."""
    bot = _get_editable(session, bot_id, user)
    pending = avatars.pending_path(request.app.state.settings.home, bot.id)
    data = pending.read_bytes() if pending.is_file() else b""
    ext = avatars.sniff_ext(data)
    if ext is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no_pending_avatar")
    _store_avatar(request, session, bot, data, ext)
    pending.unlink()
    return bot_out(request, session, bot, user)


@router.delete("/{bot_id}/avatar/pending", status_code=status.HTTP_204_NO_CONTENT)
def discard_avatar(bot_id: int, request: Request, session: SessionDep, user: CurrentUser) -> None:
    """Drops a generated candidate without touching the current avatar."""
    bot = _get_editable(session, bot_id, user)
    avatars.pending_path(request.app.state.settings.home, bot.id).unlink(missing_ok=True)
