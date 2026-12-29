"""Shared harness account API. Secrets are write-only."""

import os
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from team_bot.accounts import cli
from team_bot.accounts.service import (
    BASE_URL_HARNESSES,
    HARNESS_KINDS,
    HARNESSES,
    REGIONS,
    account_env,
    antigravity_home,
    codex_home,
    get_secret,
    logged_in,
    make_default,
    remove_files,
    set_secret,
    write_codex_auth,
    write_zcode_key,
    zcode_home,
)
from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.db import utcnow
from team_bot.envvars.service import mask
from team_bot.harness.acp import find_zcode_cli
from team_bot.models import Bot, HarnessAccount, User

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

Harness = Literal["claude", "codex", "antigravity", "codebuddy", "zcode"]
Kind = Literal["subscription", "api_key"]


def _clean_url(v: str | None) -> str | None:
    v = (v or "").strip().rstrip("/")
    if v and not v.startswith(("https://", "http://")):
        raise ValueError("must start with http:// or https://")
    return v or None


class AccountIn(BaseModel):
    """Create request.

    ``secret`` is the Claude token or API key, the Codex, CodeBuddy or
    ZCode API key, or a pasted Codex ``auth.json`` for Codex subscriptions.
    Codex and ZCode subscriptions may leave it out and log in from the page.
    ``region`` is the CodeBuddy edition or the ZCode platform.
    """

    harness: Harness
    name: str = Field(min_length=1, max_length=64)
    kind: Kind
    secret: str | None = Field(default=None, max_length=20_000)
    base_url: str | None = Field(default=None, max_length=255)
    region: str | None = Field(default=None, max_length=32)
    model: str | None = Field(default=None, max_length=64)
    note: str = Field(default="", max_length=500)
    is_default: bool = False

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        return _clean_url(v)


class AccountPatch(BaseModel):
    """Partial update; ``secret`` is replaced only when given."""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    secret: str | None = Field(default=None, max_length=20_000)
    base_url: str | None = Field(default=None, max_length=255)
    region: str | None = Field(default=None, max_length=32)
    model: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        return _clean_url(v)


class DefaultIn(BaseModel):
    """Whether the account becomes its harness's default."""

    on: bool = True


class AccountOut(BaseModel):
    """An account with its secret masked."""

    id: int
    harness: str
    name: str
    kind: str
    base_url: str | None
    region: str | None
    model: str | None
    is_default: bool
    note: str
    masked_secret: str | None
    logged_in: bool
    status: str
    status_detail: str
    checked_at: datetime | None
    bot_count: int
    created_by_name: str | None
    updated_by_name: str | None
    can_delete: bool
    created_at: datetime
    updated_at: datetime


class LoginOut(BaseModel):
    """State of a Codex device login, ZCode web login, or Antigravity OAuth login."""

    status: str
    url: str | None
    code: str | None
    needs_input: bool = False
    message: str


class LoginCodeIn(BaseModel):
    """Authorization code (or full callback URL) pasted by the user."""

    code: str = Field(min_length=1, max_length=4096)


def _name(session: Session, user_id: int | None) -> str | None:
    user = session.get(User, user_id) if user_id else None
    return user.display_name if user else None


def _out(request: Request, session: Session, account: HarnessAccount, user: User) -> AccountOut:
    home = request.app.state.settings.home
    secret = get_secret(request.app.state.cipher, account)
    bots = session.scalar(select(func.count()).where(Bot.account_id == account.id)) or 0
    return AccountOut(
        id=account.id,
        harness=account.harness,
        name=account.name,
        kind=account.kind,
        base_url=account.base_url,
        region=account.region,
        model=account.model,
        is_default=account.is_default,
        note=account.note,
        masked_secret=mask(secret, False) if secret else None,
        logged_in=logged_in(home, account, secret is not None),
        status=account.status,
        status_detail=account.status_detail,
        checked_at=account.checked_at,
        bot_count=bots,
        created_by_name=_name(session, account.created_by),
        updated_by_name=_name(session, account.updated_by),
        can_delete=user.is_admin or account.created_by == user.id,
        created_at=account.created_at,
        updated_at=account.updated_at,
    )


def _get(session: Session, account_id: int) -> HarnessAccount:
    account = session.get(HarnessAccount, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="account_not_found")
    return account


def _invalid(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _set_status(account: HarnessAccount, ok: bool, detail: str) -> None:
    account.status = "ok" if ok else "error"
    account.status_detail = detail[:500]
    account.checked_at = utcnow()


def _region(harness: str, region: str | None) -> str | None:
    """Validates ``region`` for ``harness``; harnesses without regions get None."""
    allowed = REGIONS.get(harness)
    if allowed is None:
        if region:
            raise _invalid("region_not_supported")
        return None
    region = (region or "").strip() or allowed[0]
    if region not in allowed:
        raise _invalid("invalid_region")
    return region


def _check_base_url(harness: str, kind: str, base_url: str | None) -> None:
    if base_url and not (harness in BASE_URL_HARNESSES and kind == "api_key"):
        raise _invalid("base_url_not_supported")


def _needs_secret(harness: str, kind: str) -> bool:
    """Codex, ZCode and Antigravity subscriptions can log in from the page instead."""
    return not (kind == "subscription" and harness in ("codex", "zcode", "antigravity"))


async def _store_secret(request: Request, account: HarnessAccount, secret: str) -> None:
    """Saves a new secret; Codex and ZCode credentials also go into the account's home."""
    home = request.app.state.settings.home
    if account.harness == "antigravity":
        raise _invalid("antigravity_subscription_uses_login")
    if account.harness == "codex" and account.kind == "subscription":
        try:
            write_codex_auth(home, account.id, secret)
        except ValueError as exc:
            raise _invalid(str(exc)) from exc
        account.status, account.status_detail = "unknown", ""
        return
    if account.harness == "zcode":
        if account.kind == "subscription":
            raise _invalid("zcode_subscription_uses_login")
        try:
            write_zcode_key(home, account.id, account.region or "zai", secret)
        except ValueError as exc:
            raise _invalid(str(exc)) from exc
    set_secret(request.app.state.cipher, account, secret)
    account.status, account.status_detail = "unknown", ""
    if account.harness == "codex":
        ok, detail = await cli.codex_api_key_login(codex_home(home, account.id), secret)
        if not ok:
            _set_status(account, False, f"codex 登录失败：{detail}")


class ServerLoginOut(BaseModel):
    """Last check of a harness's own login on the server (the fallback).

    ``status`` is ``ok``, ``failed`` or ``unknown`` (not checked since the
    server started).
    """

    harness: str
    status: str
    detail: str
    checked_at: datetime | None


_SERVER_SECRETS = (
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "OPENAI_API_KEY",
    "CODEBUDDY_API_KEY",
    "CODEBUDDY_AUTH_TOKEN",
)
"""Server environment credentials masked in check output."""


def _server_out(request: Request, harness: str) -> ServerLoginOut:
    found = request.app.state.server_logins.get(harness)
    if found is None:
        return ServerLoginOut(harness=harness, status="unknown", detail="", checked_at=None)
    return ServerLoginOut(harness=harness, **found)


@router.get("/server", response_model=list[ServerLoginOut])
def server_logins(request: Request, _: CurrentUser) -> list[ServerLoginOut]:
    """The server login of every account harness, as last checked."""
    return [_server_out(request, h) for h in HARNESSES]


@router.post("/server/{harness}/test", response_model=ServerLoginOut)
async def test_server_login(harness: Harness, request: Request, _: CurrentUser) -> ServerLoginOut:
    """Sends a one-line prompt through the CLI with no account applied.

    This is what bots fall back to when neither the bot nor the harness has an
    account: the CLI's own login, or credentials in the server environment.
    """
    driver = request.app.state.harnesses.get(harness)
    secrets = [os.environ.get(name, "") for name in _SERVER_SECRETS]
    ok, detail = await cli.check(harness, {}, secrets, driver)
    request.app.state.server_logins[harness] = {
        "status": "ok" if ok else "failed",
        "detail": detail,
        "checked_at": utcnow(),
    }
    return _server_out(request, harness)


@router.get("", response_model=list[AccountOut])
def list_accounts(request: Request, session: SessionDep, user: CurrentUser) -> list[AccountOut]:
    """All shared accounts, grouped by harness with defaults first."""
    rows = session.scalars(
        select(HarnessAccount).order_by(
            HarnessAccount.harness, HarnessAccount.is_default.desc(), HarnessAccount.id
        )
    )
    return [_out(request, session, a, user) for a in rows]


@router.post("", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
async def create_account(
    body: AccountIn, request: Request, session: SessionDep, user: CurrentUser
) -> AccountOut:
    """Adds an account any member can then use and maintain."""
    secret = (body.secret or "").strip()
    if body.kind not in HARNESS_KINDS[body.harness]:
        raise _invalid("kind_not_supported")
    if not secret and _needs_secret(body.harness, body.kind):
        raise _invalid("secret_required")
    _check_base_url(body.harness, body.kind, body.base_url)
    account = HarnessAccount(
        harness=body.harness,
        name=body.name.strip(),
        kind=body.kind,
        base_url=body.base_url,
        region=_region(body.harness, body.region),
        model=(body.model or "").strip() or None,
        note=body.note,
        created_by=user.id,
        updated_by=user.id,
    )
    session.add(account)
    session.flush()
    if secret:
        await _store_secret(request, account, secret)
    if body.is_default:
        make_default(session, account, True)
    session.commit()
    request.app.state.harnesses.invalidate()
    return _out(request, session, account, user)


@router.patch("/{account_id}", response_model=AccountOut)
async def update_account(
    account_id: int, body: AccountPatch, request: Request, session: SessionDep, user: CurrentUser
) -> AccountOut:
    """Edits an account; any member may, so colleagues can rotate keys."""
    account = _get(session, account_id)
    fields = body.model_dump(exclude_unset=True)
    if body.name is not None:
        account.name = body.name.strip()
    if body.note is not None:
        account.note = body.note
    if "model" in fields:
        account.model = (body.model or "").strip() or None
    if "base_url" in fields:
        _check_base_url(account.harness, account.kind, body.base_url)
        account.base_url = body.base_url
    if "region" in fields:
        region = _region(account.harness, body.region)
        if region != account.region:
            account.region = region
            account.status, account.status_detail = "unknown", ""
            secret = get_secret(request.app.state.cipher, account)
            if (
                account.harness == "zcode"
                and account.kind == "api_key"
                and secret
                and not body.secret
            ):
                await _store_secret(request, account, secret)
    if body.secret and body.secret.strip():
        await _store_secret(request, account, body.secret.strip())
    account.updated_by = user.id
    session.commit()
    request.app.state.harnesses.invalidate()
    return _out(request, session, account, user)


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    account_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> Response:
    """Removes an account (its creator or an admin); its bots fall back to the default."""
    account = _get(session, account_id)
    if not (user.is_admin or account.created_by == user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_account_creator")
    await request.app.state.logins.cancel(account.id)
    for bot in session.scalars(select(Bot).where(Bot.account_id == account.id)):
        bot.account_id = None
    session.delete(account)
    session.commit()
    remove_files(request.app.state.settings.home, account_id)
    request.app.state.harnesses.invalidate()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{account_id}/default", response_model=AccountOut)
def set_default(
    account_id: int, body: DefaultIn, request: Request, session: SessionDep, user: CurrentUser
) -> AccountOut:
    """Makes the account its harness's default, or clears that."""
    account = _get(session, account_id)
    make_default(session, account, body.on)
    account.updated_by = user.id
    session.commit()
    request.app.state.harnesses.invalidate()
    return _out(request, session, account, user)


@router.post("/{account_id}/test", response_model=AccountOut)
async def test_account(
    account_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> AccountOut:
    """Sends a one-line prompt through the CLI under this account."""
    account = _get(session, account_id)
    state = request.app.state
    secret = get_secret(state.cipher, account)
    if not logged_in(state.settings.home, account, secret is not None):
        _set_status(account, False, "还没有登录")
    else:
        env = account_env(state.cipher, state.settings.home, account)
        driver = state.harnesses.get(account.harness)
        ok, detail = await cli.check(account.harness, env, [secret] if secret else [], driver)
        _set_status(account, ok, detail)
        if ok:
            state.harnesses.invalidate()
    session.commit()
    return _out(request, session, account, user)


def _login_out(job: cli.LoginJob | None) -> LoginOut:
    if job is None:
        return LoginOut(status="idle", url=None, code=None, needs_input=False, message="")
    return LoginOut(
        status=job.status,
        url=job.url,
        code=job.code,
        needs_input=job.needs_input,
        message=job.message,
    )


@router.post("/{account_id}/login", response_model=LoginOut)
async def start_login(
    account_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> LoginOut:
    """Starts an interactive CLI login for a Codex, ZCode, or Antigravity subscription."""
    account = _get(session, account_id)
    if account.harness not in ("codex", "zcode", "antigravity") or account.kind != "subscription":
        raise _invalid("login_only_for_codex_zcode_or_antigravity_subscription")
    home = request.app.state.settings.home
    try:
        if account.harness == "codex":
            spec = cli.codex_login(codex_home(home, account.id))
        elif account.harness == "antigravity":
            spec = cli.antigravity_login(antigravity_home(home, account.id))
        else:
            spec = cli.zcode_login(
                find_zcode_cli(), zcode_home(home, account.id), account.region or "zai"
            )
        job = await request.app.state.logins.start(account.id, spec)
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    account.updated_by = user.id
    session.commit()
    return _login_out(job)


@router.post("/{account_id}/login/code", response_model=LoginOut)
async def submit_login_code(
    account_id: int, body: LoginCodeIn, request: Request, session: SessionDep, user: CurrentUser
) -> LoginOut:
    """Submits a pasted OAuth authorization code (or callback URL) for a running login."""
    account = _get(session, account_id)
    try:
        job = await request.app.state.logins.submit_code(account.id, body.code)
    except RuntimeError as exc:
        raise _invalid(str(exc)) from exc
    if job.status == "done":
        account.status, account.status_detail = "unknown", ""
        account.updated_by = user.id
        session.commit()
        request.app.state.harnesses.invalidate()
    return _login_out(job)


@router.get("/{account_id}/login", response_model=LoginOut)
def login_status(account_id: int, request: Request, session: SessionDep, user: CurrentUser):
    """State of the account's login."""
    _get(session, account_id)
    return _login_out(request.app.state.logins.get(account_id))


@router.delete("/{account_id}/login", response_model=LoginOut)
async def cancel_login(
    account_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> LoginOut:
    """Stops a running login."""
    _get(session, account_id)
    logins = request.app.state.logins
    await logins.cancel(account_id)
    return _login_out(logins.get(account_id))
