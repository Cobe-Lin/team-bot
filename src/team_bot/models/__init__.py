"""ORM models. Importing this package registers every table on ``Base.metadata``."""

from team_bot.models.bot import Bot, BotEnvBinding, BotSpec
from team_bot.models.envvar import EnvVar
from team_bot.models.project import Project, Repo
from team_bot.models.setting import InstanceSetting
from team_bot.models.spec import Spec
from team_bot.models.user import EmailVerification, User

__all__ = [
    "Bot",
    "BotEnvBinding",
    "BotSpec",
    "EmailVerification",
    "EnvVar",
    "InstanceSetting",
    "Project",
    "Repo",
    "Spec",
    "User",
]
