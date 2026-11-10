"""FastAPI dependencies for authenticated routes."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from team_bot.auth.security import TokenService
from team_bot.db import get_session
from team_bot.models import User

_bearer = HTTPBearer(auto_error=False)

SessionDep = Annotated[Session, Depends(get_session)]


def get_tokens(request: Request) -> TokenService:
    """Returns the app's token service."""
    return request.app.state.tokens


def get_current_user(
    session: SessionDep,
    tokens: Annotated[TokenService, Depends(get_tokens)],
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    """Resolves the verified user from the ``Authorization: Bearer`` header.

    Raises:
        HTTPException: 401 if the token is missing, invalid or revoked.
    """
    claims = tokens.verify(creds.credentials, "access") if creds else None
    user = session.get(User, claims.user_id) if claims else None
    if user is None or claims.version != user.token_version or not user.is_verified:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="not_authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> User:
    """Allows only admins through.

    Raises:
        HTTPException: 403 for non-admin users.
    """
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="admin_required")
    return user


AdminUser = Annotated[User, Depends(require_admin)]
