"""Admin-editable instance settings layered over environment configuration.

A value saved in the ``instance_settings`` table wins over the corresponding
``TEAM_BOT_*`` environment variable. Secrets are encrypted at rest and never
returned by the API.
"""

import base64
import time
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from team_bot.auth.deps import AdminUser, CurrentUser, SessionDep
from team_bot.bots.avatar import sniff_ext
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
        # Feishu app credentials for the meeting-minutes feature.
        _Key("feishu_app_id"),
        _Key("feishu_app_secret", secret=True),
        # Legacy 工具 Bot settings, only read to seed the 后台助手 system bot.
        _Key("tool_harness"),
        _Key("tool_model"),
    )
}

DEFAULTS = {"tool_harness": "claude"}


def get_setting(session: Session, cipher: Cipher, settings: Settings, name: str) -> str | None:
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
    feishu_app_id: str | None
    feishu_app_secret_set: bool


class InstanceSettingsIn(BaseModel):
    """Update; omitted fields are unchanged, empty strings clear overrides."""

    image_api_base: Annotated[str | None, Field(max_length=500)] = None
    image_model: Annotated[str | None, Field(max_length=100)] = None
    image_api_key: Annotated[str | None, Field(max_length=500)] = None
    feishu_app_id: Annotated[str | None, Field(max_length=100)] = None
    feishu_app_secret: Annotated[str | None, Field(max_length=200)] = None


router = APIRouter(prefix="/api/admin/settings", tags=["admin"])


def _read(request: Request, session: Session) -> InstanceSettingsOut:
    cipher, settings = request.app.state.cipher, request.app.state.settings

    def get(name: str) -> str | None:
        return get_setting(session, cipher, settings, name)

    return InstanceSettingsOut(
        image_api_base=get("image_api_base"),
        image_model=get("image_model"),
        image_api_key_set=bool(get("image_api_key")),
        feishu_app_id=get("feishu_app_id"),
        feishu_app_secret_set=bool(get("feishu_app_secret")),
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
    return {
        "ai_avatar": bool(s.image_api_base and s.image_api_key_set),
        "meeting_minutes": bool(s.feishu_app_id and s.feishu_app_secret_set),
    }


class ImageTestIn(BaseModel):
    """Values to test; omitted or empty fields use the saved settings."""

    image_api_base: Annotated[str | None, Field(max_length=500)] = None
    image_model: Annotated[str | None, Field(max_length=100)] = None
    image_api_key: Annotated[str | None, Field(max_length=500)] = None


class ImageTestOut(BaseModel):
    """Result of one real image generation."""

    ok: bool
    error: str | None = None
    hint: str | None = None
    elapsed_ms: int
    format: str | None = None
    size: int | None = None
    preview: str | None = None


_TEST_PROMPT = "A simple flat icon of a friendly robot face on a soft blue background, no text."
_MIME = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}


def _hint(base: str, error: str) -> str | None:
    if "HTTP 401" in error or "HTTP 403" in error:
        return "Key 无效或没有这个模型的权限。"
    if "HTTP 404" in error and not base.rstrip("/").endswith("/v1"):
        return "接口地址可能要以 /v1 结尾。"
    if "HTTP 400" in error or "HTTP 422" in error:
        return "检查模型名是否正确。"
    if any(f"HTTP {code}" in error for code in (502, 503, 504)):
        return "网关或本机代理连不上目标地址，检查地址和网络。"
    return None


@router.post("/image/test", response_model=ImageTestOut)
async def test_image(
    body: ImageTestIn, request: Request, session: SessionDep, _: AdminUser
) -> ImageTestOut:
    """Generates one small image with the given or saved settings.

    Unsaved form values can be tested before saving. The key is never echoed.
    """
    cipher, settings = request.app.state.cipher, request.app.state.settings

    def pick(name: str) -> str | None:
        value = (getattr(body, name) or "").strip()
        return value or get_setting(session, cipher, settings, name)

    base, key, model = pick("image_api_base"), pick("image_api_key"), pick("image_model")
    if not base or not key:
        return ImageTestOut(ok=False, error="接口地址和 API Key 都要填写。", elapsed_ms=0)
    start = time.monotonic()
    try:
        data = await request.app.state.image_generator(base, key, model, _TEST_PROMPT)
    except Exception as exc:  # noqa: BLE001 - shown to the admin
        error = str(exc).replace(key, "***") or type(exc).__name__
        elapsed = int((time.monotonic() - start) * 1000)
        return ImageTestOut(ok=False, error=error, hint=_hint(base, error), elapsed_ms=elapsed)
    elapsed = int((time.monotonic() - start) * 1000)
    ext = sniff_ext(data)
    if ext is None:
        return ImageTestOut(ok=False, error="接口返回的内容不是图片。", elapsed_ms=elapsed)
    preview = f"data:{_MIME[ext]};base64,{base64.b64encode(data).decode()}"
    return ImageTestOut(ok=True, elapsed_ms=elapsed, format=ext, size=len(data), preview=preview)


class FeishuTestIn(BaseModel):
    """Values to test; omitted or empty fields use the saved settings."""

    feishu_app_id: Annotated[str | None, Field(max_length=100)] = None
    feishu_app_secret: Annotated[str | None, Field(max_length=200)] = None


class FeishuTestOut(BaseModel):
    """Result of one tenant-access-token call."""

    ok: bool
    error: str | None = None
    hint: str | None = None
    elapsed_ms: int
    app_name: str | None = None


def _feishu_hint(error: str) -> str | None:
    if "app_access_token" in error or "10003" in error or "10014" in error:
        return "App ID 或 App Secret 不正确，去飞书开放平台的应用「凭证与基础信息」页核对。"
    if "ConnectError" in error or "Timed out" in error or "connect" in error.lower():
        return "连不上 open.feishu.cn，检查服务器网络或代理设置。"
    return None


@router.post("/feishu/test", response_model=FeishuTestOut)
async def test_feishu(
    body: FeishuTestIn, request: Request, session: SessionDep, _: AdminUser
) -> FeishuTestOut:
    """Fetches one tenant access token with the given or saved credentials."""
    import time as _time

    from team_bot.meetings.feishu import FeishuClient, FeishuError

    cipher, settings = request.app.state.cipher, request.app.state.settings

    def pick(name: str) -> str | None:
        value = (getattr(body, name) or "").strip()
        return value or get_setting(session, cipher, settings, name)

    app_id, secret = pick("feishu_app_id"), pick("feishu_app_secret")
    if not app_id or not secret:
        return FeishuTestOut(ok=False, error="App ID 和 App Secret 都要填写。", elapsed_ms=0)
    start = _time.monotonic()
    try:
        payload = await FeishuClient(app_id, secret).test()
    except FeishuError as exc:
        elapsed = int((_time.monotonic() - start) * 1000)
        return FeishuTestOut(
            ok=False, error=exc.msg, hint=_feishu_hint(exc.msg), elapsed_ms=elapsed
        )
    except Exception as exc:  # noqa: BLE001 - shown to the admin
        elapsed = int((_time.monotonic() - start) * 1000)
        error = str(exc) or type(exc).__name__
        return FeishuTestOut(ok=False, error=error, hint=_feishu_hint(error), elapsed_ms=elapsed)
    elapsed = int((_time.monotonic() - start) * 1000)
    return FeishuTestOut(ok=True, elapsed_ms=elapsed, app_name=payload.get("name"))
