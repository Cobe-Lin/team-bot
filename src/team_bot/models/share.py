"""Read-only links to a selection of chat messages."""

from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base, UtcDateTime, utcnow


class Share(Base):
    """A link that shows chosen messages of a chat to people outside it.

    Attributes:
        token: Unguessable id used in the link.
        chat_id: Chat the messages come from.
        creator_id: Member who created the link; only they can revoke it.
        title: Heading shown on the shared page.
        message_ids: Shared messages, in chat order.
        visibility: ``login`` (any signed-in user) or ``public`` (anyone).
        revoked_at: Set when the link was turned off.
    """

    __tablename__ = "shares"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    creator_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=None
    )
    title: Mapped[str] = mapped_column(String(120), default="")
    message_ids: Mapped[list] = mapped_column(JSON, default=list)
    visibility: Mapped[str] = mapped_column(String(16), default="login")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
