"""Running scheduled tasks and turning plain language into cron."""

import json
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from team_bot.chats.service import post_message
from team_bot.db import utcnow
from team_bot.harness.oneshot import OneShotError, complete
from team_bot.models import Chat, ChatMember, Schedule

logger = logging.getLogger(__name__)

PARSE_PROMPT = """把下面的定时任务描述转换成 JSON，只输出 JSON，不要解释，不要调用任何工具。
格式：{{"cron": "五段 crontab 表达式（分 时 日 月 周）", "timezone": "IANA 时区",
"instruction": "每次触发时发给 Bot 的完整指令"}}
用户默认时区：{timezone}
当前时间：{now}
描述：{text}"""


class ParseError(Exception):
    """The description could not be turned into a schedule."""


WEEKDAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
"""Day names in standard cron order: 0 (and 7) is Sunday."""


def _weekday(token: str) -> int:
    token = token.strip().lower()
    if token in WEEKDAYS:
        return WEEKDAYS.index(token)
    if token.isdigit() and int(token) <= 7:
        return int(token) % 7
    raise ValueError(f"invalid day of week {token!r}")


def cron_weekdays(field: str) -> str:
    """Rewrites a standard cron day-of-week field as explicit day names.

    APScheduler 3 numbers weekdays from Monday (0 = Monday), while crontab,
    the UI and the models that write schedules count from Sunday (0 = Sunday,
    1 = Monday). Passing numbers straight through would move every task a
    day later, so ``1`` becomes ``mon`` here.

    Raises:
        ValueError: If the field is not a valid day-of-week expression.
    """
    if field in ("*", "?"):
        return "*"
    days: set[int] = set()
    for part in field.split(","):
        spec, _, step_text = part.partition("/")
        step = int(step_text) if step_text.isdigit() and int(step_text) > 0 else None
        if step_text and step is None:
            raise ValueError(f"invalid step in {part!r}")
        if spec == "*":
            first, last = 0, 6
        elif "-" in spec:
            start, end = spec.split("-", 1)
            first, last = _weekday(start), _weekday(end)
            if end.strip() == "7":
                last = 7
        else:
            first = last = _weekday(spec)
            if step:
                last = 6
        if last < first:
            last += 7  # wraps past Saturday, e.g. ``sat-sun`` or ``5-1``
        days.update(day % 7 for day in range(first, last + 1, step or 1))
    return ",".join(WEEKDAYS[day] for day in sorted(days))


def make_trigger(cron: str, timezone: str) -> CronTrigger:
    """Builds a cron trigger from a standard five-field crontab expression.

    Raises:
        ValueError: If the expression or time zone is invalid.
    """
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown time zone {timezone}") from exc
    fields = cron.split()
    if len(fields) != 5:
        raise ValueError("cron must have five fields")
    minute, hour, day, month, weekday = fields
    return CronTrigger(
        minute=minute,
        hour=hour,
        day=day,
        month=month,
        day_of_week=cron_weekdays(weekday),
        timezone=zone,
    )


def next_run(cron: str, timezone: str) -> datetime | None:
    """Returns the next fire time of a valid schedule, or ``None``."""
    try:
        return make_trigger(cron, timezone).get_next_fire_time(None, utcnow())
    except ValueError:
        return None


def extract_json(text: str) -> dict:
    """Returns the first JSON object embedded in ``text``.

    Raises:
        ParseError: If no object parses.
    """
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ParseError("no JSON object in reply")


async def parse_description(state, text: str, timezone: str, *, user_id: int | None = None) -> dict:
    """Asks the tool model to turn a description into cron, zone and instruction.

    Raises:
        ParseError: If the model fails or returns an unusable schedule.
    """
    prompt = PARSE_PROMPT.format(
        timezone=timezone, now=utcnow().astimezone(_zone(timezone)).isoformat(), text=text
    )
    try:
        reply = await complete(state, prompt, user_id=user_id, source="schedule_parse")
    except OneShotError as exc:
        raise ParseError(str(exc)) from exc
    data = extract_json(reply)
    result = {
        "cron": str(data.get("cron", "")).strip(),
        "timezone": str(data.get("timezone") or timezone).strip(),
        "instruction": str(data.get("instruction") or text).strip(),
    }
    try:
        make_trigger(result["cron"], result["timezone"])
    except ValueError as exc:
        raise ParseError(str(exc)) from exc
    return result


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def run_schedule(state, schedule_id: int) -> str:
    """Posts the task's instruction to its chat and wakes the bot.

    Safe to call from any thread.

    Returns:
        The recorded status: ``ok`` or a short error.
    """
    with state.session_factory() as session:
        schedule = session.get(Schedule, schedule_id)
        if schedule is None:
            return "missing"
        chat = session.get(Chat, schedule.chat_id)
        member = session.scalar(
            select(ChatMember).where(
                ChatMember.chat_id == schedule.chat_id, ChatMember.bot_id == schedule.bot_id
            )
        )
        status = "ok"
        if chat is None or member is None:
            status = "Bot 已不在目标会话中"
        else:
            post_message(
                session,
                state.hub,
                chat,
                kind="text",
                content=f"[定时任务] {schedule.instruction}",
                meta={"schedule_id": schedule.id},
            )
        schedule.last_run_at = utcnow()
        schedule.last_status = status
        chat_id, bot_id = schedule.chat_id, schedule.bot_id
        session.commit()
    if status == "ok":
        state.runner.submit(chat_id, bot_id)
    return status


class Scheduler:
    """Keeps an APScheduler job for every enabled schedule.

    The ``schedules`` table is the source of truth; jobs are rebuilt from it
    when the server starts, so restarts never lose a task.
    """

    def __init__(self, state) -> None:
        """Creates a stopped scheduler bound to the app state."""
        self._state = state
        self._scheduler: AsyncIOScheduler | None = None

    def start(self) -> None:
        """Starts on the running loop and loads every enabled schedule."""
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._scheduler.start()
        with self._state.session_factory() as session:
            for schedule in session.scalars(select(Schedule).where(Schedule.enabled)):
                self.sync(schedule)

    def shutdown(self) -> None:
        """Stops firing jobs."""
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None

    def sync(self, schedule: Schedule) -> None:
        """Adds, replaces or removes the job for ``schedule``."""
        if self._scheduler is None:
            return
        job_id = _job_id(schedule.id)
        if not schedule.enabled:
            self.remove(schedule.id)
            return
        try:
            trigger = make_trigger(schedule.cron, schedule.timezone)
        except ValueError:
            logger.warning("Schedule %s has an invalid cron; skipping", schedule.id)
            self.remove(schedule.id)
            return
        self._scheduler.add_job(
            run_schedule,
            trigger,
            args=[self._state, schedule.id],
            id=job_id,
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=300,
        )

    def remove(self, schedule_id: int) -> None:
        """Removes the job for a schedule, if any."""
        if self._scheduler is None:
            return
        if self._scheduler.get_job(_job_id(schedule_id)) is not None:
            self._scheduler.remove_job(_job_id(schedule_id))

    def job_ids(self) -> list[str]:
        """Returns the ids of scheduled jobs."""
        return [job.id for job in self._scheduler.get_jobs()] if self._scheduler else []


def _job_id(schedule_id: int) -> str:
    return f"schedule:{schedule_id}"
