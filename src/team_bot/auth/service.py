"""Account operations shared by the HTTP API and the CLI."""

import secrets
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from team_bot.auth.security import hash_password, hash_token
from team_bot.db import utcnow
from team_bot.mailer import Mail
from team_bot.models import Chat, EmailVerification, User

VERIFICATION_TTL = timedelta(hours=24)
RESEND_COOLDOWN = timedelta(seconds=60)


class EmailTakenError(Exception):
    """Raised when registering an email that already has an account."""


def create_user(session: Session, email: str, password: str, display_name: str) -> User:
    """Creates an account; the first account becomes a pre-verified admin.

    Args:
        session: Open session; committed on success.
        email: Normalized email.
        password: Plain-text password.
        display_name: Name shown to others.

    Returns:
        The new user.

    Raises:
        EmailTakenError: If the email is already registered.
    """
    is_first = session.scalar(select(func.count()).select_from(User)) == 0
    user = User(
        email=email,
        display_name=display_name,
        password_hash=hash_password(password),
        is_admin=is_first,
        email_verified_at=utcnow() if is_first else None,
    )
    session.add(user)
    try:
        session.commit()
    except IntegrityError as e:
        session.rollback()
        raise EmailTakenError(email) from e
    return user


class LastAdminError(Exception):
    """Raised when an operation would leave the instance without an admin."""


def delete_user(session: Session, user: User) -> None:
    """Deletes an account and everything it owns.

    Owned bots, extensions, skill jobs, projects (with their group chats), env vars, schedules
    and memberships go via ``ON DELETE CASCADE``. The user's DMs are deleted
    explicitly since a DM without its human is useless; group messages they
    sent stay, with the sender cleared.

    Args:
        session: Open session; committed on success.
        user: Account to delete.

    Raises:
        LastAdminError: If ``user`` is the only admin.
    """
    if user.is_admin:
        admins = session.scalar(select(func.count()).select_from(User).where(User.is_admin))
        if admins <= 1:
            raise LastAdminError
    session.execute(delete(Chat).where(Chat.kind == "dm", Chat.created_by == user.id))
    session.delete(user)
    session.commit()


def issue_verification(session: Session, user: User, public_url: str) -> Mail | None:
    """Creates a fresh verification token and the email that carries it.

    Older unused tokens for the user are discarded. Returns ``None`` if a token
    was issued within ``RESEND_COOLDOWN``, to throttle resends.

    Args:
        session: Open session; committed on success.
        user: Unverified user.
        public_url: Base URL for the link.

    Returns:
        The email to send, or ``None`` when throttled.
    """
    now = utcnow()
    last = session.scalar(
        select(func.max(EmailVerification.created_at)).where(EmailVerification.user_id == user.id)
    )
    if last is not None and now - last < RESEND_COOLDOWN:
        return None
    session.execute(
        delete(EmailVerification).where(
            EmailVerification.user_id == user.id, EmailVerification.used_at.is_(None)
        )
    )
    token = secrets.token_urlsafe(32)
    session.add(
        EmailVerification(
            user_id=user.id, token_hash=hash_token(token), expires_at=now + VERIFICATION_TTL
        )
    )
    session.commit()
    link = f"{public_url}/verify-email?token={token}"
    body = (
        f"{user.display_name}，你好！\n\n"
        f"请在 24 小时内打开以下链接完成 team-bot 邮箱验证：\n\n{link}\n\n"
        "如果不是你本人注册，请忽略这封邮件。\n"
    )
    return Mail(to=user.email, subject="验证你的 team-bot 邮箱", body=body)


def consume_verification(session: Session, token: str) -> User | None:
    """Marks the user owning ``token`` as verified.

    Args:
        session: Open session; committed on success.
        token: Token from the emailed link.

    Returns:
        The verified user, or ``None`` if the token is unknown, used or expired.
    """
    now = utcnow()
    record = session.scalar(
        select(EmailVerification).where(EmailVerification.token_hash == hash_token(token))
    )
    if record is None or record.used_at is not None or record.expires_at <= now:
        return None
    user = session.get(User, record.user_id)
    record.used_at = now
    if user.email_verified_at is None:
        user.email_verified_at = now
    session.commit()
    return user


def mark_verified(session: Session, user: User) -> None:
    """Verifies a user without a token (admin action).

    Args:
        session: Open session; committed.
        user: User to verify.
    """
    if user.email_verified_at is None:
        user.email_verified_at = utcnow()
        session.commit()
