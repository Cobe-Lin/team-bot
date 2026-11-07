"""ORM models. Importing this package registers every table on ``Base.metadata``."""

from team_bot.models.approval import Approval, AuditLog, BypassGrant
from team_bot.models.bot import Bot, BotEnvBinding, BotSpec
from team_bot.models.chat import Attachment, Chat, ChatMember, Message
from team_bot.models.envvar import EnvVar
from team_bot.models.project import Project, Repo
from team_bot.models.push import PushSubscription
from team_bot.models.schedule import Schedule
from team_bot.models.setting import InstanceSetting
from team_bot.models.spec import Spec
from team_bot.models.user import EmailVerification, User

__all__ = [
    "Approval",
    "AuditLog",
    "BypassGrant",
    "Attachment",
    "Bot",
    "BotEnvBinding",
    "BotSpec",
    "Chat",
    "ChatMember",
    "EmailVerification",
    "EnvVar",
    "InstanceSetting",
    "Message",
    "Project",
    "PushSubscription",
    "Repo",
    "Schedule",
    "Spec",
    "User",
]
