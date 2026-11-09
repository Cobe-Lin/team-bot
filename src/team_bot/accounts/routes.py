"""Shared harness account API. Secrets are write-only."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from team_bot.accounts import cli
from team_bot.accounts.service import (
    account_env,
    codex_home,
    codex_logged_in,
    get_secret,
    make_default,
    remove_files,
    set_secret,
    write_codex_auth,
)
from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.db import utcnow
from team_bot.envvars.service import mask
from team_bot.models import Bot, HarnessAccount, User

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

Harness = Literal["claude", "codex"]
Kind = Literal["subscription", "api_key"]


def _clean_url(v: str | None) -> str | None:
    v = (v or "").strip().rstrip("/")
    if v and not v.startswith(("https://", "http://")):
        raise ValueError("must start with http:// or https://")
    return v or None


class AccountIn(BaseModel):
    """Create request.

    ``secret`` is the Claude token or API key, the Codex API key, or a
    pasted Codex ``auth.json`` for Codex subscriptions (optional there: the
    device login can be used instead).
    """

    harness: Harness
    name: str = Field(min_length=1, max_length=64)
    kind: Kind
    secret: str | None = Field(default=None, max_length=20_000)
    base_url: str | None = Field(default=None, max_length=255)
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
    """State of a Codex device login."""

    status: str
    url: str | None
    code: str | None
    message: str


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
        model=account.model,
        is_default=account.is_default,
        note=account.note,
        masked_secret=mask(secret, False) if secret else None,
        logged_in=codex_logged_in(home, account.id)
        if account.harness == "codex"
        else secret is not None,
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


async def _store_secret(request: Request, account: HarnessAccount, secret: str) -> None:
    """Saves a new secret; Codex keys and auth.json go into the account's home."""
    home = request.app.state.settings.home
    if account.harness == "codex" and account.kind == "subscription":
        try:
            write_codex_auth(home, account.id, secret)
        except ValueError as exc:
            raise _invalid(str(exc)) from exc
        account.status, account.status_detail = "unknown", ""
        return
    set_secret(request.app.state.cipher, account, secret)
    account.status, account.status_detail = "unknown", ""
    if account.harness == "codex":
        ok, detail = await cli.codex_api_key_login(codex_home(home, account.id), secret)
        if not ok:
            _set_status(account, False, f"codex 登录失败：{detail}")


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
    if not secret and not (body.harness == "codex" and body.kind == "subscription"):
        raise _invalid("secret_required")
    if body.base_url and not (body.harness == "claude" and body.kind == "api_key"):
        raise _invalid("base_url_only_for_claude_api_key")
    account = HarnessAccount(
        harness=body.harness,
        name=body.name.strip(),
        kind=body.kind,
        base_url=body.base_url,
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
        if body.base_url and not (account.harness == "claude" and account.kind == "api_key"):
            raise _invalid("base_url_only_for_claude_api_key")
        account.base_url = body.base_url
    if body.secret and body.secret.strip():
        await _store_secret(request, account, body.secret.strip())
    account.updated_by = user.id
    session.commit()
    return _out(request, session, account, user)


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    account_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> Response:
    """Removes an account (its creator or an admin); its bots fall back to the default."""
    account = _get(session, account_id)
    if not (user.is_admin or account.created_by == user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_account_creator")
    await request.app.state.codex_logins.cancel(account.id)
    for bot in session.scalars(select(Bot).where(Bot.account_id == account.id)):
        bot.account_id = None
    session.delete(account)
    session.commit()
    remove_files(request.app.state.settings.home, account_id)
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
    return _out(request, session, account, user)


@router.post("/{account_id}/test", response_model=AccountOut)
async def test_account(
    account_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> AccountOut:
    """Sends a one-line prompt through the CLI under this account."""
    account = _get(session, account_id)
    state = request.app.state
    if account.harness == "codex" and not codex_logged_in(state.settings.home, account.id):
        _set_status(account, False, "还没有登录")
    else:
        secret = get_secret(state.cipher, account)
        env = account_env(state.cipher, state.settings.home, account)
        ok, detail = await cli.check(account.harness, env, [secret] if secret else [])
        _set_status(account, ok, detail)
    session.commit()
    return _out(request, session, account, user)


def _login_out(job: cli.LoginJob | None) -> LoginOut:
    if job is None:
        return LoginOut(status="idle", url=None, code=None, message="")
    return LoginOut(status=job.status, url=job.url, code=job.code, message=job.message)


@router.post("/{account_id}/login", response_model=LoginOut)
async def start_login(
    account_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> LoginOut:
    """Starts a Codex device login; the person whose account it is enters the code."""
    account = _get(session, account_id)
    if account.harness != "codex" or account.kind != "subscription":
        raise _invalid("device_login_only_for_codex_subscription")
    home = codex_home(request.app.state.settings.home, account.id)
    try:
        job = await request.app.state.codex_logins.start(account.id, home)
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    account.updated_by = user.id
    session.commit()
    return _login_out(job)


@router.get("/{account_id}/login", response_model=LoginOut)
def login_status(account_id: int, request: Request, session: SessionDep, user: CurrentUser):
    """State of the account's device login."""
    _get(session, account_id)
    return _login_out(request.app.state.codex_logins.get(account_id))


@router.delete("/{account_id}/login", response_model=LoginOut)
async def cancel_login(
    account_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> LoginOut:
    """Stops a running device login."""
    _get(session, account_id)
    logins = request.app.state.codex_logins
    await logins.cancel(account_id)
    return _login_out(logins.get(account_id))
