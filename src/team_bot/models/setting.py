"""Instance-wide settings editable by admins."""

from sqlalchemy import Boolean, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from team_bot.db import Base


class InstanceSetting(Base):
    """A key/value setting. Secret values are stored encrypted in ``value``."""

    __tablename__ = "instance_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[bytes] = mapped_column(LargeBinary)
    secret: Mapped[bool] = mapped_column(Boolean, default=False)
