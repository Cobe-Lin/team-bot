"""Registering meetings in chat and fetching their minutes afterwards.

The poll loop is a small state machine driven by one-shot APScheduler jobs:
wait for the meeting to end (``vc/v1/meetings/list_by_no`` → detail), then
wait for the 妙记 artifacts, then deliver them as chat attachments and wake
the bot so it reports what it needs to do. Every check is idempotent and
persists what it learned, so restarts and manual retries are always safe.
"""

import asyncio
import json
import logging
import os
import re
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from sqlalchemy import select

from team_bot.chats.service import post_message
from team_bot.db import utcnow
from team_bot.instance.settings import get_setting
from team_bot.meetings.feishu import FeishuClient, FeishuError, LarkCliFeishuClient
from team_bot.models import Attachment, Chat, Meeting

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")

FIRST_CHECK_DELAY = timedelta(minutes=10)
"""Grace after the expected end before the first poll."""

MEETING_RECHECK = timedelta(minutes=10)
"""Re-check interval while the meeting has not ended yet."""

MEETING_DEADLINE = timedelta(hours=4)
"""Give up if the meeting has not ended this long after registration."""

ARTIFACTS_RECHECK = timedelta(minutes=5)
"""Re-check interval while 妙记 is still generating."""

ARTIFACTS_DEADLINE = timedelta(minutes=30)
"""Give up this long after the meeting ended if artifacts never appear."""

PLATFORM_LABELS = {"feishu": "飞书", "zoom": "Zoom", "google": "Google Meet"}

_MINUTES_URL = re.compile(r"/?minutes/([A-Za-z0-9]+)")
_MD_LINK = re.compile(r"^\[[^\]]*\]\((https?://[^)\s]+)\)$")
_TOPIC_IN_NOTE = re.compile(r"(?:日程主题|会议主题|主题)\s*[：:]\s*([^\n。；;（(]+)")
_CALENDAR_SHARE_RE = re.compile(
    r"^https?://(?:[^/]*\.(?:feishu\.cn|larksuite\.com)/calendar/share|applink\.(?:feishu\.cn|larksuite\.com)/client/calendar/event)",
    re.IGNORECASE,
)


def unwrap_invite_url(url: str) -> str:
    """Strips surrounding Markdown link syntax like ``[url](url)`` if present."""
    text = url.strip()
    m = _MD_LINK.match(text)
    return m.group(1).strip() if m else text


def is_feishu_calendar_share(url: str) -> bool:
    """Returns True when ``url`` is a Feishu/Lark calendar event share link."""
    return bool(_CALENDAR_SHARE_RE.match(unwrap_invite_url(url)))


def extract_topic_from_note(note: str) -> str:
    """Extracts a fallback meeting topic from note text like ``日程主题：...``."""
    m = _TOPIC_IN_NOTE.search(note or "")
    return m.group(1).strip()[:300] if m else ""


def parse_invite(url: str) -> tuple[str, str, str]:
    """Classifies a pasted meeting link.

    Returns:
        ``(platform, meeting_no, minute_token)``; at most one of the last two
        is set. ``platform`` is ``unknown`` for links we cannot handle.
    """
    text = unwrap_invite_url(url)
    match = re.match(r"https?://([^/]+)/?(.*)", text)
    if not match:
        return "unknown", "", ""
    host, raw_path = match.group(1).lower(), match.group(2)
    path = raw_path.split("?", 1)[0]
    if host == "meet.google.com":
        return "google", "", ""
    if host.endswith("feishu.cn") or host.endswith("larksuite.com"):
        minute = _MINUTES_URL.search(path)
        if minute:
            return "feishu", "", minute.group(1)
        if is_feishu_calendar_share(text):
            return "feishu", "", ""
        # Join links look like /j/<digits> or /a/<digits>; the longest digit
        # run in the path (excluding query tokens) is the meeting number.
        digits = re.findall(r"\d+", path)
        return ("feishu", max(digits, key=len), "") if digits else ("feishu", "", "")
    if host.endswith("zoom.us") or host.endswith("zoom.com.cn"):
        digits = re.findall(r"\d+", path)
        return ("zoom", max(digits, key=len), "") if digits else ("zoom", "", "")
    return "unknown", "", ""


async def _run_lark_cli(*args: str, timeout: float = 8.0) -> dict | None:
    """Runs ``lark-cli`` with a tight timeout and parses its JSON payload."""
    binary = shutil.which("lark-cli")
    if not binary:
        return None
    env = {
        **os.environ,
        "LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1",
        "LARKSUITE_CLI_NO_SKILLS_NOTIFIER": "1",
    }
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (OSError, TimeoutError):
        logger.debug("lark-cli %s failed or timed out", " ".join(args), exc_info=True)
        return None
    if proc.returncode != 0:
        return None
    text = stdout.decode("utf-8", errors="replace")
    start = text.find("{")
    if start < 0:
        return None
    try:
        payload = json.loads(text[start:])
    except ValueError:
        return None
    return payload if isinstance(payload, dict) and payload.get("ok") else None


def _parse_event_dt(slot: object) -> datetime | None:
    """Reads a datetime from a lark-cli calendar ``start_time`` / ``end_time`` dict."""
    if not isinstance(slot, dict):
        return None
    raw = slot.get("datetime") or slot.get("timestamp")
    if not raw:
        return None
    if isinstance(raw, int) or (isinstance(raw, str) and raw.isdigit()):
        try:
            return datetime.fromtimestamp(int(raw), tz=UTC)
        except (ValueError, OSError):
            return None
    try:
        return parse_start(str(raw))
    except ValueError:
        return None


def _extract_event_info(ev: dict) -> dict:
    """Normalizes one lark-cli calendar event dict into meeting fields."""
    vchat = ev.get("vchat") if isinstance(ev.get("vchat"), dict) else {}
    meeting_url = str(vchat.get("meeting_url") or "").strip()
    _, meeting_no, _ = parse_invite(meeting_url) if meeting_url else ("", "", "")
    start_dt = _parse_event_dt(ev.get("start_time"))
    end_dt = _parse_event_dt(ev.get("end_time"))
    duration_minutes: int | None = None
    if start_dt and end_dt and end_dt > start_dt:
        mins = int(round((end_dt - start_dt).total_seconds() / 60))
        if 5 <= mins <= 24 * 60:
            duration_minutes = mins
    return {
        "meeting_url": meeting_url,
        "meeting_no": meeting_no,
        "topic": str(ev.get("summary") or "").strip()[:300],
        "starts_at": start_dt,
        "duration_minutes": duration_minutes,
    }


def _pick_calendar_event(
    events: list[dict],
    *,
    topic: str = "",
    starts_at: datetime | None = None,
    meeting_no: str = "",
) -> dict | None:
    """Selects the best matching calendar event from ``events``."""
    if not events:
        return None
    clean_topic = topic.strip().lower()

    if meeting_no:
        for ev in events:
            info = _extract_event_info(ev)
            if info["meeting_no"] == meeting_no:
                return info

    scored: list[tuple[int, float, dict]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        info = _extract_event_info(ev)
        summary = info["topic"].lower()
        score = 0
        if clean_topic and summary:
            if summary == clean_topic:
                score += 100
            elif clean_topic in summary or summary in clean_topic:
                score += 60
        delta = float("inf")
        if starts_at is not None and info["starts_at"] is not None:
            delta = abs((info["starts_at"] - starts_at).total_seconds())
            if delta <= 300:
                score += 50
            elif delta <= 3600:
                score += 15
        if score == 0:
            continue
        if info["meeting_url"]:
            score += 5
        scored.append((score, delta, info))

    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored[0][2]


async def resolve_feishu_calendar_event(
    *,
    topic: str = "",
    starts_at: datetime | None = None,
    meeting_no: str = "",
) -> dict | None:
    """Resolves a Feishu calendar event's topic, time and VC meeting URL via ``lark-cli``.

    Returns a dict with ``meeting_url``, ``meeting_no``, ``topic``,
    ``starts_at`` and ``duration_minutes``, or None if unavailable/unmatched.
    """
    if not topic and starts_at is None and not meeting_no:
        return None

    if starts_at is not None:
        local = starts_at.astimezone(SHANGHAI)
        win_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
        win_end = local.replace(hour=23, minute=59, second=59, microsecond=0)
    else:
        now_local = utcnow().astimezone(SHANGHAI)
        win_start = now_local - timedelta(hours=2)
        win_end = now_local + timedelta(days=14)

    payload = await _run_lark_cli(
        "calendar",
        "+agenda",
        "--start",
        win_start.isoformat(),
        "--end",
        win_end.isoformat(),
        "--as",
        "user",
    )
    events = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(events, list):
        match = _pick_calendar_event(
            events, topic=topic, starts_at=starts_at, meeting_no=meeting_no
        )
        if match is not None:
            return match

    if topic.strip():
        search = await _run_lark_cli(
            "calendar",
            "+search-event",
            "--query",
            topic.strip(),
            "--as",
            "user",
        )
        raw = search.get("data") if isinstance(search, dict) else None
        found = raw.get("items") if isinstance(raw, dict) else raw
        if isinstance(found, list):
            return _pick_calendar_event(
                found, topic=topic, starts_at=starts_at, meeting_no=meeting_no
            )
    return None


def parse_start(text: str) -> datetime:
    """Parses a meeting start time the way an agent would pass it in.

    Accepts ISO 8601 (with offset or ``Z``), ``YYYY-MM-DD HH:MM`` and
    ``YYYY/MM/DD HH:MM``; naive values are read as Asia/Shanghai. Returns a
    timezone-aware UTC datetime.

    Raises:
        ValueError: If the text is not a recognizable datetime.
    """
    raw = text.strip()
    candidates = [raw]
    if " " in raw:
        date, _, clock = raw.partition(" ")
        candidates.append(f"{date}T{clock}")
    for candidate in candidates:
        try:
            moment = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=SHANGHAI)
        return moment.astimezone(UTC)
    for pattern in ("%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M", "%m-%d %H:%M"):
        try:
            moment = datetime.strptime(raw, pattern)
        except ValueError:
            continue
        if pattern == "%m-%d %H:%M":
            moment = moment.replace(year=utcnow().astimezone(SHANGHAI).year)
        return moment.replace(tzinfo=SHANGHAI).astimezone(UTC)
    raise ValueError(f"无法解析会议时间：{raw!r}")


def feishu_credentials(state) -> tuple[str, str] | None:
    """Reads the admin-configured Feishu app credentials, if complete."""
    with state.session_factory() as session:
        app_id = get_setting(session, state.cipher, state.settings, "feishu_app_id")
        secret = get_setting(session, state.cipher, state.settings, "feishu_app_secret")
    return (app_id, secret) if app_id and secret else None


def fmt_time(moment: datetime | None) -> str:
    """Formats a moment as ``MM-DD HH:MM`` in Asia/Shanghai."""
    if moment is None:
        return "—"
    return moment.astimezone(SHANGHAI).strftime("%m-%d %H:%M")


def meeting_line(meeting: Meeting) -> str:
    """One-line summary of a meeting for agent-facing lists."""
    label = PLATFORM_LABELS.get(meeting.platform, meeting.platform)
    status = {
        "pending": "等待会议结束",
        "done": "纪要已发到本会话",
        "unsupported": "该平台暂不支持自动拉取",
        "cancelled": "已取消",
    }.get(meeting.status, f"未成功（{meeting.last_error or '未知原因'}）")
    return (
        f"- id={meeting.id}「{meeting.topic or meeting.invite_url}」{label}会议"
        f"（{meeting.meeting_no or '会议号未知'}），"
        f"时间 {fmt_time(meeting.starts_at)} ~ {fmt_time(meeting.ends_at)}，{status}"
    )


def register_meeting(
    state,
    *,
    owner_id: int,
    bot_id: int,
    chat_id: int,
    invite_url: str,
    duration_minutes: int,
    topic: str = "",
    note: str = "",
    starts_at: datetime | None = None,
) -> Meeting:
    """Persists a meeting, announces it in its chat and schedules the poll.

    ``starts_at`` defaults to now; the first poll is armed for the expected
    end. The caller is responsible for having validated the link
    (:func:`parse_invite`).
    """
    from team_bot.models import Bot, User

    clean_url = unwrap_invite_url(invite_url)
    duration = timedelta(minutes=max(5, min(duration_minutes, 24 * 60)))
    platform, meeting_no, minute_token = parse_invite(clean_url)
    clean_topic = (topic.strip() or extract_topic_from_note(note))[:300]
    start = starts_at or utcnow()
    with state.session_factory() as session:
        chat = session.get(Chat, chat_id)
        bot = session.get(Bot, bot_id)
        owner = session.get(User, owner_id)
        meeting = Meeting(
            owner_id=owner_id,
            bot_id=bot_id,
            chat_id=chat_id,
            project_id=chat.project_id,
            platform=platform,
            invite_url=clean_url[:500],
            meeting_no=meeting_no,
            topic=clean_topic,
            note=note[:500],
            minute_token=minute_token,
            starts_at=start,
            # A direct 妙记 link means the meeting is already over.
            ends_at=start if minute_token else start + duration,
        )
        session.add(meeting)
        session.flush()
        if platform == "feishu":
            label = meeting.meeting_no or clean_url
            title_part = f"「{meeting.topic}」" if meeting.topic else ""
            content = (
                f"{owner.display_name} 给 {bot.name} 登记了会议{title_part}（{label}），"
                f"{fmt_time(meeting.starts_at)} ~ {fmt_time(meeting.ends_at)}，"
                "结束后自动拉取飞书妙记并发到这里"
            )
        else:
            meeting.status = "unsupported"
            title_part = f"「{meeting.topic}」" if meeting.topic else ""
            content = (
                f"{owner.display_name} 给 {bot.name} 登记了会议{title_part}（{clean_url}）。"
                f"{PLATFORM_LABELS.get(platform, platform)} 暂不支持自动拉取纪要，仅作记录"
            )
        post_message(
            session,
            state.hub,
            chat,
            kind="system",
            content=content,
            meta={"meeting_id": meeting.id},
        )
        session.commit()
        state.meeting_scheduler.sync(meeting)
        return meeting


def _meeting_deadline(meeting: Meeting) -> datetime:
    """Latest time we keep waiting for the meeting to end (4h past scheduled end)."""
    anchor = max(meeting.ends_at, meeting.registered_at)
    return anchor + MEETING_DEADLINE


def _make_feishu_client(state, meeting: Meeting) -> FeishuClient | LarkCliFeishuClient | None:
    """Returns an app-credential Feishu client, falling back to host ``lark-cli``."""
    creds = feishu_credentials(state)
    if creds is not None:
        return FeishuClient(*creds)
    if not state.settings.fake_harness and LarkCliFeishuClient.has_binary():
        return LarkCliFeishuClient(
            topic=meeting.topic,
            starts_at=meeting.starts_at,
            ends_at=meeting.ends_at,
        )
    return None


async def check_meeting(state, meeting_id: int) -> str:
    """Runs one poll cycle for a pending meeting, then re-arms or delivers.

    Returns:
        A short status line, also shown by the ``fetch_meeting_minutes`` tool.
    """
    scheduler = state.meeting_scheduler
    session = state.session_factory()
    try:
        meeting = session.get(Meeting, meeting_id)
        if meeting is None or meeting.status != "pending":
            return "该会议不在等待纪要的状态"
        meeting.attempts += 1
        client = _make_feishu_client(state, meeting)
        if client is None:
            return _fail(
                state,
                session,
                meeting,
                "管理后台还没配置飞书应用凭证（App ID / App Secret），且主机未登录 lark-cli",
            )
        now = utcnow()
        try:
            return await _cycle(state, session, scheduler, meeting, client, now)
        except FeishuError as exc:
            # Keep whatever the cycle already learned, then retry or give up.
            deadline = (
                meeting.ended_at + ARTIFACTS_DEADLINE
                if meeting.ended_at is not None
                else _meeting_deadline(meeting)
            )
            if now < deadline:
                session.commit()
                scheduler.schedule_check(meeting.id, now + MEETING_RECHECK)
                return f"飞书接口暂时不可用（{exc.msg}），稍后重试"
            return _fail(state, session, meeting, exc.msg)
    finally:
        session.close()


async def _cycle(
    state,
    session,
    scheduler,
    meeting: Meeting,
    client: FeishuClient | LarkCliFeishuClient,
    now: datetime,
) -> str:
    """One attempt through the state machine; commits and re-arms as it goes."""
    if not meeting.minute_token:
        # A 妙记 link carries its token already; otherwise resolve the meeting
        # number and wait for the platform to report an end time.
        if not meeting.meeting_id:
            found = await client.find_meeting(meeting.meeting_no)
            if found is not None:
                meeting.meeting_id = str(found.get("meeting_id") or "")
        if meeting.meeting_id:
            detail = await client.meeting_detail(meeting.meeting_id)
            topic = str(detail.get("topic") or "").strip()
            if topic:
                meeting.topic = topic[:300]
            started = FeishuClient.started_at_of(detail)
            ended = FeishuClient.ended_at_of(detail)
            if started:
                meeting.started_at = started
            if ended:
                meeting.ended_at = ended
            if meeting.ended_at:
                meeting.minute_token = client.minute_token_of(detail)

        if meeting.ended_at and not meeting.minute_token:
            if now < meeting.ended_at + timedelta(minutes=5):
                session.commit()
                scheduler.schedule_check(meeting.id, now + ARTIFACTS_RECHECK)
                return "会议刚结束，妙记或智能纪要尚未生成，稍后再查"
            return _fail(
                state,
                session,
                meeting,
                "会议已结束但没有找到妙记或智能纪要（可能未开启妙记、云录制或智能纪要）",
            )
        if not meeting.minute_token:
            if now < _meeting_deadline(meeting):
                session.commit()
                scheduler.schedule_check(meeting.id, now + MEETING_RECHECK)
                return "会议还没结束，稍后再查"
            return _fail(state, session, meeting, "会议一直没有结束或查不到，已放弃自动拉取")

    artifacts = await client.minutes_artifacts(meeting.minute_token)
    if not meeting.topic and str(artifacts.get("title") or "").strip():
        meeting.topic = str(artifacts["title"]).strip()[:300]
    if not str(artifacts.get("summary") or "").strip() and not (artifacts.get("todos") or []):
        deadline = (meeting.ended_at or meeting.registered_at) + ARTIFACTS_DEADLINE
        if now < deadline:
            session.commit()
            scheduler.schedule_check(meeting.id, now + ARTIFACTS_RECHECK)
            return "妙记还在生成，稍后再查"
        return _fail(state, session, meeting, "妙记生成超时，稍后可用 fetch_meeting_minutes 重试")

    await _deliver(state, session, meeting, client, artifacts)
    return "纪要已生成并作为附件发到会话，请阅读并汇总需要跟进的事项"


def _fail(state, session, meeting: Meeting, reason: str) -> str:
    """Marks the meeting failed, announces it and stops polling."""
    from team_bot.models import Bot

    meeting.status = "failed"
    meeting.last_error = reason[:500]
    chat = session.get(Chat, meeting.chat_id)
    bot = session.get(Bot, meeting.bot_id)
    retry = f"可以让 {bot.name} 用 fetch_meeting_minutes 重试" if bot else "可稍后手动重试"
    post_message(
        session,
        state.hub,
        chat,
        kind="system",
        content=(
            f"「{meeting.topic or meeting.meeting_no}」的会议纪要没有拉到：{reason}。"
            f"确认会议开启了妙记后，{retry}"
        ),
        meta={"meeting_id": meeting.id},
    )
    session.commit()
    state.meeting_scheduler.remove(meeting.id)
    return f"拉取失败：{reason}"


def _minutes_markdown(meeting: Meeting, artifacts: dict) -> str:
    """Renders the artifacts as the Markdown file posted to the chat."""
    lines = [f"# 会议纪要：{meeting.topic or meeting.meeting_no}", ""]
    lines.append(f"- 平台：飞书会议（{meeting.meeting_no}）")
    if meeting.started_at or meeting.ended_at:
        lines.append(f"- 时间：{fmt_time(meeting.started_at)} ~ {fmt_time(meeting.ended_at)}")
    lines.append(f"- 邀请链接：{meeting.invite_url}")
    lines.append("")
    body = str(artifacts.get("markdown_body") or "").strip()
    if body:
        lines += [body, ""]
        return "\n".join(lines).strip() + "\n"
    summary = str(artifacts.get("summary") or "").strip()
    if summary:
        lines += ["## AI 总结", "", summary, ""]
    todos = artifacts.get("todos") or []
    if todos:
        lines += ["## 待办事项", ""]
        for todo in todos:
            if isinstance(todo, dict):
                text = str(todo.get("content") or todo.get("text") or todo).strip()
            else:
                text = str(todo).strip()
            if text:
                lines.append(f"- [ ] {text}")
        lines.append("")
    chapters = artifacts.get("chapters") or []
    if chapters:
        lines += ["## 章节", ""]
        for chapter in chapters:
            if isinstance(chapter, dict):
                title = str(chapter.get("chapter_title") or chapter.get("title") or "").strip()
                if title:
                    lines.append(f"- {title}")
        lines.append("")
    keywords = artifacts.get("keywords") or []
    if keywords:
        words = [str(k.get("keyword") or k) if isinstance(k, dict) else str(k) for k in keywords]
        lines += ["## 关键词", "", "、".join(w for w in words if w), ""]
    if not any((summary, todos, chapters, keywords)):
        lines += ["（平台没有返回 AI 总结或待办，请查看逐字稿附件）", ""]
    return "\n".join(lines).strip() + "\n"


async def _deliver(
    state,
    session,
    meeting: Meeting,
    client: FeishuClient | LarkCliFeishuClient,
    artifacts: dict,
) -> None:
    """Writes the minutes files, posts them as attachments and wakes the bot."""
    topic = re.sub(r"[/\\\s:：|*?\"<>]+", "-", meeting.topic or "").strip("-")[:40]
    base = f"{topic or meeting.meeting_no or 'meeting'}-{meeting.id}"
    folder = state.settings.home / "uploads" / f"chat-{meeting.chat_id}"
    folder.mkdir(parents=True, exist_ok=True)

    files: list[tuple[str, str, str]] = [  # (filename, content, content_type)
        (f"{base}-纪要.md", _minutes_markdown(meeting, artifacts), "text/markdown")
    ]
    try:
        transcript = await client.minutes_transcript(meeting.minute_token)
    except FeishuError:
        logger.warning("transcript fetch failed for meeting %s", meeting.id, exc_info=True)
        transcript = None
    if transcript:
        files.append((f"{base}-逐字稿.txt", transcript, "text/plain"))

    chat = session.get(Chat, meeting.chat_id)
    metas = []
    for filename, content, content_type in files:
        path = folder / f"{uuid.uuid4().hex[:12]}-{filename}"
        path.write_text(content, encoding="utf-8")
        att = Attachment(
            chat_id=meeting.chat_id,
            uploader_id=None,
            filename=filename,
            path=str(path),
            size=path.stat().st_size,
            content_type=content_type,
        )
        session.add(att)
        session.flush()
        metas.append(
            {
                "id": att.id,
                "filename": att.filename,
                "size": att.size,
                "content_type": att.content_type,
            }
        )
    note = f"（重点关注：{meeting.note}）" if meeting.note else ""
    msg = post_message(
        session,
        state.hub,
        chat,
        kind="text",
        content=(
            f"[会议纪要] 「{meeting.topic or meeting.meeting_no}」的纪要已生成"
            f"（{fmt_time(meeting.started_at)} ~ {fmt_time(meeting.ended_at)}）。"
            f"请阅读附件，汇总需要你跟进执行的事项并回复到本会话{note}"
        ),
        meta={"meeting_id": meeting.id, "attachments": metas},
    )
    for meta in metas:
        session.get(Attachment, meta["id"]).message_id = msg.id
    meeting.status = "done"
    meeting.last_error = ""
    meeting.minutes_attachment_id = metas[0]["id"]
    session.commit()
    state.meeting_scheduler.remove(meeting.id)
    state.runner.submit(meeting.chat_id, meeting.bot_id)


class MeetingScheduler:
    """One-shot jobs that poll each pending meeting.

    The ``meetings`` table is the source of truth; ``start()`` re-arms every
    pending row so restarts never lose a meeting.
    """

    def __init__(self, state) -> None:
        """Creates a stopped scheduler bound to the app state."""
        self._state = state
        self._scheduler: AsyncIOScheduler | None = None

    def start(self) -> None:
        """Starts on the running loop and re-arms every pending meeting without polling early."""
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._scheduler.start()
        now = utcnow()
        with self._state.session_factory() as session:
            for meeting in session.scalars(select(Meeting).where(Meeting.status == "pending")):
                when = max(now + timedelta(minutes=1), meeting.ends_at + FIRST_CHECK_DELAY)
                self.schedule_check(meeting.id, when)

    def shutdown(self) -> None:
        """Stops firing jobs."""
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None

    def sync(self, meeting: Meeting) -> None:
        """Arms a pending meeting's job, or removes it for any other status."""
        if meeting.status != "pending":
            self.remove(meeting.id)
            return
        self.schedule_check(meeting.id, max(utcnow(), meeting.ends_at + FIRST_CHECK_DELAY))

    def schedule_check(self, meeting_id: int, when: datetime) -> None:
        """(Re-)arms one check at ``when``."""
        if self._scheduler is None:
            return
        self._scheduler.add_job(
            check_meeting,
            DateTrigger(run_date=when),
            args=[self._state, meeting_id],
            id=f"meeting:{meeting_id}",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=600,
        )

    def remove(self, meeting_id: int) -> None:
        """Removes the job for a meeting, if any."""
        if self._scheduler is None:
            return
        job_id = f"meeting:{meeting_id}"
        if self._scheduler.get_job(job_id) is not None:
            self._scheduler.remove_job(job_id)

    def job_ids(self) -> list[str]:
        """Returns the ids of scheduled jobs."""
        return [job.id for job in self._scheduler.get_jobs()] if self._scheduler else []
