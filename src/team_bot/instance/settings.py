"""Admin-editable instance settings layered over environment configuration.

A value saved in the ``instance_settings`` table wins over the corresponding
``TEAM_BOT_*`` environment variable. Secrets are encrypted at rest and never
returned by the API.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from team_bot.auth.deps import AdminUser, CurrentUser, SessionDep
from team_bot.config import Settings
from team_bot.crypto import Cipher
from team_bot.models import InstanceSetting

_CONTEXT = "instance_setting"


@dataclass(frozen=True)
class _Key:
    name: str
    secret: bool = False
    env_attr: str | None = None


KEYS = {
    k.name: k
    for k in (
        _Key("image_api_base", env_attr="image_api_base"),
        _Key("image_api_key", secret=True, env_attr="image_api_key"),
        _Key("image_model", env_attr="image_model"),
        _Key("tool_harness"),
        _Key("tool_model"),
    )
}

DEFAULTS = {"tool_harness": "claude"}


def get_setting(
    session: Session, cipher: Cipher, settings: Settings, name: str
) -> str | None:
    """Reads a setting: database value, else environment, else default.

    Args:
        session: Database session.
        cipher: Cipher for secret values.
        settings: Environment settings.
        name: Key from :data:`KEYS`.
    """
    key = KEYS[name]
    row = session.get(InstanceSetting, name)
    if row is not None:
        raw = cipher.decrypt(row.value, _CONTEXT) if row.secret else row.value.decode()
        return raw or None
    if key.env_attr:
        value = getattr(settings, key.env_attr)
        if value:
            return value
    return DEFAULTS.get(name)


def set_setting(session: Session, cipher: Cipher, name: str, value: str | None) -> None:
    """Stores a setting; ``None`` deletes the override (falls back to env)."""
    key = KEYS[name]
    row = session.get(InstanceSetting, name)
    if value is None:
        if row is not None:
            session.delete(row)
        return
    data = cipher.encrypt(value, _CONTEXT) if key.secret else value.encode()
    if row is None:
        session.add(InstanceSetting(key=name, value=data, secret=key.secret))
    else:
        row.value, row.secret = data, key.secret


class InstanceSettingsOut(BaseModel):
    """Settings as shown to admins; secrets only report whether they are set."""

    image_api_base: str | None
    image_model: str | None
    image_api_key_set: bool
    tool_harness: str | None
    tool_model: str | None


class InstanceSettingsIn(BaseModel):
    """Update; omitted fields are unchanged, empty strings clear overrides."""

    image_api_base: Annotated[str | None, Field(max_length=500)] = None
    image_model: Annotated[str | None, Field(max_length=100)] = None
    image_api_key: Annotated[str | None, Field(max_length=500)] = None
    tool_harness: Annotated[str | None, Field(max_length=32)] = None
    tool_model: Annotated[str | None, Field(max_length=64)] = None


router = APIRouter(prefix="/api/admin/settings", tags=["admin"])


def _read(request: Request, session: Session) -> InstanceSettingsOut:
    cipher, settings = request.app.state.cipher, request.app.state.settings

    def get(name: str) -> str | None:
        return get_setting(session, cipher, settings, name)

    return InstanceSettingsOut(
        image_api_base=get("image_api_base"),
        image_model=get("image_model"),
        image_api_key_set=bool(get("image_api_key")),
        tool_harness=get("tool_harness"),
        tool_model=get("tool_model"),
    )


@router.get("", response_model=InstanceSettingsOut)
def read_settings(request: Request, session: SessionDep, _: AdminUser) -> InstanceSettingsOut:
    """Returns instance settings."""
    return _read(request, session)


@router.put("", response_model=InstanceSettingsOut)
def update_settings(
    body: InstanceSettingsIn, request: Request, session: SessionDep, _: AdminUser
) -> InstanceSettingsOut:
    """Updates instance settings."""
    for name, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            set_setting(session, request.app.state.cipher, name, value.strip() or None)
    session.commit()
    return _read(request, session)


@router.get("/features")
def features(request: Request, session: SessionDep, _: CurrentUser) -> dict:
    """Tells any user which optional features are configured."""
    s = _read(request, session)
    return {"ai_avatar": bool(s.image_api_base and s.image_api_key_set)}
