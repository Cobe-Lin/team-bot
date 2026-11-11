"""HTTP endpoints for accounts and sessions."""

from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Cookie,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from sqlalchemy import select

from team_bot.auth import service
from team_bot.auth.deps import AdminUser, CurrentUser, SessionDep, get_tokens
from team_bot.auth.schemas import (
    AdminCreateUserRequest,
    DirectoryUser,
    EmailRequest,
    LoginRequest,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
    UserOut,
    VerifyRequest,
)
from team_bot.auth.security import DUMMY_PASSWORD_HASH, TokenService, verify_password
from team_bot.config import Settings
from team_bot.mailer import send_quietly
from team_bot.models import User

REFRESH_COOKIE = "team_bot_refresh"
_COOKIE_PATH = "/api/auth"

router = APIRouter(prefix="/api/auth", tags=["auth"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin"])
users_router = APIRouter(prefix="/api/users", tags=["users"])

TokensDep = Annotated[TokenService, Depends(get_tokens)]


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _send_verification(
    request: Request, background: BackgroundTasks, session: SessionDep, user: User
) -> None:
    mail = service.issue_verification(session, user, _settings(request).resolved_public_url)
    if mail is not None:
        background.add_task(send_quietly, request.app.state.mailer, mail)


def _secure_cookie(request: Request) -> bool:
    """Whether the refresh cookie needs ``Secure``.

    A browser on the server's own machine may use plain ``http://localhost``
    even when the instance also has an https address (``--tunnel``,
    ``--tailscale``); a ``Secure`` cookie would not be kept there.
    """
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        return True
    if request.url.hostname in ("localhost", "127.0.0.1", "::1"):
        return False
    return _settings(request).resolved_public_url.startswith("https://")


def _start_session(
    request: Request, response: Response, tokens: TokenService, user: User
) -> TokenResponse:
    """Issues an access token and sets the refresh cookie."""
    response.set_cookie(
        REFRESH_COOKIE,
        tokens.issue(user.id, "refresh", user.token_version),
        max_age=int(tokens.refresh_ttl.total_seconds()),
        path=_COOKIE_PATH,
        httponly=True,
        samesite="strict",
        secure=_secure_cookie(request),
    )
    settings = _settings(request)
    return TokenResponse(
        access_token=tokens.issue(user.id, "access", user.token_version),
        expires_in=settings.access_token_minutes * 60,
        user=UserOut.model_validate(user),
    )


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(
    body: RegisterRequest, request: Request, background: BackgroundTasks, session: SessionDep
) -> RegisterResponse:
    """Creates an account and emails a verification link.

    The very first account becomes an admin and needs no verification.
    """
    try:
        user = service.create_user(session, body.email, body.password, body.display_name)
    except service.EmailTakenError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="email_taken") from None
    if not user.is_verified:
        _send_verification(request, background, session, user)
    return RegisterResponse(
        user=UserOut.model_validate(user), verification_required=not user.is_verified
    )


@router.post("/verify")
def verify(body: VerifyRequest, session: SessionDep) -> UserOut:
    """Consumes an emailed verification token."""
    user = service.consume_verification(session, body.token)
    if user is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid_token")
    return UserOut.model_validate(user)


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED)
def resend_verification(
    body: EmailRequest, request: Request, background: BackgroundTasks, session: SessionDep
) -> None:
    """Re-sends the verification email.

    Always answers 202 so the endpoint cannot be used to probe which emails
    are registered.
    """
    user = session.scalar(select(User).where(User.email == body.email))
    if user is not None and not user.is_verified:
        _send_verification(request, background, session, user)


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    tokens: TokensDep,
) -> TokenResponse:
    """Exchanges email and password for an access token and refresh cookie.

    Repeated failures for the same email and client address are refused with
    429 for a while (``login_rate_limit`` per 15 minutes).
    """
    limiter = request.app.state.login_limiter
    key = f"{body.email.lower()}|{request.client.host if request.client else ''}"
    if limiter.blocked(key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail="too_many_attempts")
    user = session.scalar(select(User).where(User.email == body.email))
    if not verify_password(user.password_hash if user else DUMMY_PASSWORD_HASH, body.password):
        limiter.fail(key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials")
    limiter.reset(key)
    if not user.is_verified:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="email_not_verified")
    return _start_session(request, response, tokens, user)


@router.post("/refresh")
def refresh(
    request: Request,
    response: Response,
    session: SessionDep,
    tokens: TokensDep,
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
) -> TokenResponse:
    """Rotates the refresh cookie and returns a new access token."""
    claims = tokens.verify(refresh_token, "refresh") if refresh_token else None
    user = session.get(User, claims.user_id) if claims else None
    if user is None or claims.version != user.token_version or not user.is_verified:
        response.delete_cookie(REFRESH_COOKIE, path=_COOKIE_PATH)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="not_authenticated")
    return _start_session(request, response, tokens, user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response) -> None:
    """Clears the refresh cookie on this device."""
    response.delete_cookie(REFRESH_COOKIE, path=_COOKIE_PATH)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(user: CurrentUser, response: Response, session: SessionDep) -> None:
    """Revokes every outstanding token for the current user."""
    user.token_version += 1
    session.add(user)
    session.commit()
    response.delete_cookie(REFRESH_COOKIE, path=_COOKIE_PATH)


@router.get("/me")
def me(user: CurrentUser) -> UserOut:
    """Returns the current user."""
    return UserOut.model_validate(user)


@users_router.get("")
def directory(_: CurrentUser, session: SessionDep) -> list[DirectoryUser]:
    """Lists verified colleagues by name, so members can pick whom to invite."""
    users = session.scalars(
        select(User).where(User.email_verified_at.is_not(None)).order_by(User.display_name)
    )
    return [DirectoryUser.model_validate(u) for u in users]


@admin_router.get("/users")
def list_users(_: AdminUser, session: SessionDep) -> list[UserOut]:
    """Lists all accounts, newest first."""
    users = session.scalars(select(User).order_by(User.id.desc()))
    return [UserOut.model_validate(u) for u in users]


@admin_router.post("/users", status_code=status.HTTP_201_CREATED)
def admin_create_user(body: AdminCreateUserRequest, _: AdminUser, session: SessionDep) -> UserOut:
    """Creates a pre-verified account, bypassing email verification.

    Raises:
        HTTPException: 409 if the email is already registered.
    """
    try:
        user = service.create_user(session, body.email, body.password, body.display_name)
    except service.EmailTakenError:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="email_taken") from None
    user.is_admin = user.is_admin or body.is_admin
    service.mark_verified(session, user)
    return UserOut.model_validate(user)


@admin_router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_user(user_id: int, admin: AdminUser, session: SessionDep) -> None:
    """Deletes an account and its data; admins cannot delete themselves.

    Raises:
        HTTPException: 404 if missing, 422 for self or the last admin.
    """
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="user_not_found")
    if user.id == admin.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="cannot_delete_self")
    try:
        service.delete_user(session, user)
    except service.LastAdminError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="last_admin") from None


@admin_router.post("/users/{user_id}/verify")
def admin_verify(user_id: int, _: AdminUser, session: SessionDep) -> UserOut:
    """Verifies an account manually, e.g. when SMTP is not configured."""
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="user_not_found")
    service.mark_verified(session, user)
    return UserOut.model_validate(user)
