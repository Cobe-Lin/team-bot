"""Server-side implementations of the team-bot MCP tools.

Bots reach these through ``python -m team_bot.mcp_proxy``, which forwards each
call to ``POST /api/internal/mcp/{tool}`` with the turn's run token. Dangerous
tools ask the permission broker themselves, so approval does not depend on
whether the agent CLI routes MCP calls through its permission hook.
"""

import asyncio
import mimetypes
import re
import shutil
import sys
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import func, or_, select

from team_bot.bots.presets import is_background
from team_bot.bots.service import get_smtp
from team_bot.chats.service import post_message
from team_bot.danger.broker import TEAM_BOT_MCP, audit
from team_bot.envvars.service import bound_env_vars, decrypt_value
from team_bot.harness.base import McpServerSpec, ToolRequest
from team_bot.mailer import Mail, Mailer, SmtpMailer
from team_bot.models import Attachment, Bot, Chat, ChatMember, Extension, User


class ToolError(Exception):
    """A tool failure reported back to the agent as text."""


Handler = Callable[..., Awaitable[str]]
TOOLS: dict[str, Handler] = {}


def tool(name: str) -> Callable[[Handler], Handler]:
    """Registers a tool handler ``(state, run, args) -> str``."""

    def register(fn: Handler) -> Handler:
        TOOLS[name] = fn
        return fn

    return register


async def call_tool(state, run, name: str, args: dict) -> str:
    """Runs a tool for a turn.

    Raises:
        ToolError: Unknown tool, refused approval or bad arguments.
    """
    handler = TOOLS.get(name)
    if handler is None:
        raise ToolError(f"未知工具：{name}")
    return await handler(state, run, args)


async def ask(state, run, name: str, args: dict, summary: str) -> None:
    """Routes a tool call through the broker; raises if a human denies it."""
    req = ToolRequest(f"mcp__{TEAM_BOT_MCP}__{name}", "mcp", args, summary=summary)
    if not await state.broker.check(run, req):
        raise ToolError("操作未获批准")


def mcp_specs(state, run) -> list[McpServerSpec]:
    """The MCP server attached to every turn."""
    internal_url = getattr(state, "internal_url", None) or state.settings.internal_url
    return [
        McpServerSpec(
            TEAM_BOT_MCP,
            sys.executable,
            ["-m", "team_bot.mcp_proxy"],
            env={"TEAM_BOT_URL": internal_url, "TEAM_BOT_RUN_TOKEN": run.token},
        )
    ]


@tool("get_secret")
async def get_secret(state, run, args: dict) -> str:
    """Returns a sensitive env var bound to the bot, after approval."""
    name = str(args.get("name", "")).strip()
    if name not in run.context.secret_names:
        raise ToolError(f"没有绑定名为 {name} 的敏感变量")
    await ask(state, run, "get_secret", {"name": name}, f"读取敏感变量 {name}")
    with state.session_factory() as session:
        bot = session.get(Bot, run.bot_id)
        member = session.scalar(
            select(ChatMember).where(
                ChatMember.chat_id == run.chat_id, ChatMember.bot_id == run.bot_id
            )
        )
        chat = session.get(Chat, run.chat_id)
        project_id = chat.project_id if chat else None
        found = [
            v
            for v in bound_env_vars(session, bot, member, project_id)
            if v.name == name and v.sensitive
        ]
        var = found[-1] if found else None
        if var is None:
            raise ToolError(f"没有绑定名为 {name} 的敏感变量")
        audit(session, "secret.read", bot_id=run.bot_id, chat_id=run.chat_id, name=name)
        session.commit()
        return decrypt_value(state.cipher, var)


#: Largest file a bot may send, matching the user upload limit.
SEND_FILE_MAX = 50 * 1024 * 1024
#: Files one reply may carry.
SEND_FILE_PER_REPLY = 10


def _workspace_file(run, raw: str) -> Path:
    """Resolves ``raw`` to a file inside the turn's working directories.

    Raises:
        ToolError: Outside the workspace, missing, or too large.
    """
    roots = [Path(r).resolve() for r in (run.context.cwd, *run.context.writable_roots)]
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path(run.context.cwd) / path
    path = path.resolve()
    if not any(path.is_relative_to(root) for root in roots):
        raise ToolError("只能发送工作目录里的文件")
    if not path.is_file():
        raise ToolError(f"文件不存在：{raw}")
    if path.stat().st_size > SEND_FILE_MAX:
        raise ToolError("文件超过 50MB，无法发送")
    return path


@tool("send_file")
async def send_file(state, run, args: dict) -> str:
    """Attaches a workspace file to the bot's current reply."""
    raw = str(args.get("path", "")).strip()
    if not raw:
        raise ToolError("缺少文件路径")
    if len(run.attachments) >= SEND_FILE_PER_REPLY:
        raise ToolError(f"一条回复最多发送 {SEND_FILE_PER_REPLY} 个文件")
    src = _workspace_file(run, raw)
    name = Path(str(args.get("filename") or "").strip() or src.name).name[:200] or "file"
    folder = state.settings.home / "uploads" / f"chat-{run.chat_id}"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{uuid.uuid4().hex[:12]}-{name}"
    await asyncio.to_thread(shutil.copyfile, src, dest)
    content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    with state.session_factory() as session:
        att = Attachment(
            chat_id=run.chat_id,
            uploader_id=None,
            message_id=run.message_id,
            filename=name,
            path=str(dest),
            size=dest.stat().st_size,
            content_type=content_type,
        )
        session.add(att)
        session.commit()
        info = {"id": att.id, "filename": name, "size": att.size, "content_type": content_type}
    run.attachments.append(info)
    return f"已发送 {name}，它会显示在你这条回复里，不必再贴路径。"


_EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")


def _bot_mailer(state, bot: Bot) -> tuple[Mailer, str | None]:
    """Returns the bot's own SMTP mailer, else the instance mailer with its name."""
    smtp = get_smtp(state.cipher, bot)
    if smtp and smtp.get("host"):
        mailer = SmtpMailer(
            host=smtp["host"],
            port=int(smtp.get("port") or 587),
            sender=bot.email or smtp.get("user") or f"{bot.name}@{smtp['host']}",
            user=smtp.get("user") or None,
            password=smtp.get("password") or None,
            starttls=bool(smtp.get("starttls", True)),
            use_ssl=bool(smtp.get("ssl", False)),
        )
        return mailer, bot.name
    return state.mailer, bot.name


@tool("send_email")
async def send_email(state, run, args: dict) -> str:
    """Sends a plain-text email as the bot, after approval."""
    raw = args.get("to") or []
    to = [str(x).strip() for x in ([raw] if isinstance(raw, str) else raw) if str(x).strip()]
    subject = str(args.get("subject", "")).strip()
    body = str(args.get("body", ""))
    if not to or len(to) > 20 or not all(_EMAIL_RE.match(x) for x in to):
        raise ToolError("收件人地址无效")
    if not subject:
        raise ToolError("缺少邮件主题")
    await ask(
        state,
        run,
        "send_email",
        {"to": to, "subject": subject},
        f"发邮件给 {', '.join(to)}，主题「{subject}」",
    )
    with state.session_factory() as session:
        bot = session.get(Bot, run.bot_id)
        mailer, sender_name = _bot_mailer(state, bot)
    try:
        for address in to:
            mail = Mail(to=address, subject=subject, body=body, sender_name=sender_name)
            await asyncio.to_thread(mailer.send, mail)
    except Exception as exc:  # noqa: BLE001 - reported to the agent
        raise ToolError(f"邮件发送失败：{exc}") from exc
    with state.session_factory() as session:
        audit(session, "email.sent", bot_id=run.bot_id, chat_id=run.chat_id, to=to, subject=subject)
        session.commit()
    return f"已发送邮件给 {', '.join(to)}"


_DRAFT_REPLY = "已生成草稿卡片，等待用户在卡片上确认"


def _post_draft(state, run, draft_type: str, data: dict) -> None:
    meta = {"draft_type": draft_type, "status": "pending", "data": data}
    title = data.get("name") or data.get("title") or ""
    with state.session_factory() as session:
        chat = session.get(Chat, run.chat_id)
        post_message(
            session, state.hub, chat, kind="draft", bot_id=run.bot_id, content=title, meta=meta
        )


def _editable_bot(session, run, bot_id: int) -> Bot:
    """The bot ``bot_id`` if the human who started the turn may edit it."""
    from team_bot.bots.routes import can_edit_bot

    user = session.get(User, run.trigger_user_id) if run.trigger_user_id else None
    bot = session.get(Bot, bot_id)
    if user is None or bot is None or is_background(bot) or not can_edit_bot(bot, user):
        raise ToolError(f"没有找到发起人可以修改的 bot：id={bot_id}")
    return bot


def _post_bot_draft(state, run, args: dict) -> str:
    from team_bot.drafts.routes import BotDraft

    if args.get("bot_id") is not None:
        # Unset name or persona keep the bot's current values.
        with state.session_factory() as session:
            bot = _editable_bot(session, run, int(args["bot_id"]))
            target = bot.name
            args = {"name": bot.name, "description": bot.description} | {
                k: v for k, v in args.items() if v is not None
            }
    try:
        draft = BotDraft.model_validate(args)
    except ValidationError as exc:
        raise ToolError(f"草稿字段无效：{exc.errors()[0]['msg']}") from exc
    if draft.harness and state.harnesses.get(draft.harness) is None:
        raise ToolError(f"不支持的 harness：{draft.harness}")
    data = draft.model_dump()
    if draft.bot_id is not None:
        data["target_name"] = target
    _post_draft(state, run, "bot", data)
    return _DRAFT_REPLY


@tool("draft_bot")
async def draft_bot(state, run, args: dict) -> str:
    """Posts a bot draft card; the bot is created (or, with ``bot_id``, updated) on confirm."""
    return _post_bot_draft(state, run, args)


@tool("update_bot")
async def update_bot(state, run, args: dict) -> str:
    """Posts a card that updates an existing bot in place once a human confirms it."""
    if args.get("bot_id") is None:
        raise ToolError("需要 bot_id：先用 list_my_bots 找到要修改的 bot")
    return _post_bot_draft(state, run, args)


def _self_or_owner_note(session, run) -> Bot:
    """The bot taking the turn, if the human who started it may edit the bot.

    Raises:
        ToolError: Telling the agent who can change it instead.
    """
    try:
        return _editable_bot(session, run, run.bot_id)
    except ToolError:
        bot = session.get(Bot, run.bot_id)
        owner = session.get(User, bot.owner_id) if bot and bot.owner_id else None
        who = f"所有者 {owner.display_name}" if owner else "管理员"
        raise ToolError(
            f"发起人不能修改这个 bot，只有{who}可以。把建议整理好，请对方转告{who}。"
        ) from None


@tool("get_self")
async def get_self(state, run, args: dict) -> str:
    """Returns the configuration of the bot taking the turn, for the bot's editors."""
    with state.session_factory() as session:
        bot = _self_or_owner_note(session, run)
    return await get_bot(state, run, {"bot_id": bot.id})


@tool("update_self")
async def update_self(state, run, args: dict) -> str:
    """Posts a card that updates the bot taking the turn once its editor confirms."""
    with state.session_factory() as session:
        bot_id = _self_or_owner_note(session, run).id
    return _post_bot_draft(state, run, {**args, "bot_id": bot_id})


@tool("list_my_bots")
async def list_my_bots(state, run, args: dict) -> str:
    """Lists the bots the human who started the turn may edit."""
    from team_bot.bots.routes import can_edit_bot

    with state.session_factory() as session:
        user = session.get(User, run.trigger_user_id) if run.trigger_user_id else None
        if user is None:
            return "当前对话没有发起人，无法列出 bot"
        bots = [
            b
            for b in session.scalars(select(Bot).order_by(Bot.id))
            if b.id != run.bot_id and not is_background(b) and can_edit_bot(b, user)
        ]
        lines = [
            f"- id={b.id} {b.name}（{b.harness}{' · ' + b.model if b.model else ''}）"
            + (f"：{b.description[:80].replace(chr(10), ' ')}" if b.description else "")
            for b in bots
        ]
    return "\n".join(lines) if lines else "发起人还没有可以修改的 bot"


@tool("get_bot")
async def get_bot(state, run, args: dict) -> str:
    """Returns the full configuration of a bot the requester may edit."""
    try:
        bot_id = int(args["bot_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ToolError("需要 bot_id") from exc
    with state.session_factory() as session:
        bot = _editable_bot(session, run, bot_id)
        mounted = [session.get(Extension, i) for i in bot.extension_ids]
        exts = ", ".join(f"id={e.id} {e.name}" for e in mounted if e) or "无"
        return "\n".join(
            [
                f"id: {bot.id}",
                f"name: {bot.name}",
                f"harness: {bot.harness}",
                f"model: {bot.model or '默认'}",
                f"effort: {bot.effort or '默认'}",
                f"extensions: {exts}",
                "系统 bot：只能改名称、人设、挂载项、harness、模型和推理强度"
                if bot.system_kind
                else "",
                "description:",
                bot.description or "（空）",
            ]
        )


def _harness_note(ext_kind: str, parts: dict | None) -> str:
    from team_bot.extensions import compat

    only = compat.supported_harnesses(ext_kind, parts)
    return f"（仅 {'/'.join(only)} 可用）" if only else ""


@tool("list_extensions")
async def list_extensions(state, run, args: dict) -> str:
    """Lists skills and plugins the human who started the turn can mount."""
    with state.session_factory() as session:
        visible = Extension.visibility == "public"
        if run.trigger_user_id is not None:
            visible = or_(visible, Extension.owner_id == run.trigger_user_id)
        exts = session.scalars(select(Extension).where(visible).order_by(Extension.id))
        lines = [
            f"- id={e.id} [{'插件' if e.kind == 'plugin' else 'Skill'}] {e.name}"
            + _harness_note(e.kind, e.components)
            + (f"：{e.description[:200]}" if e.description else "")
            + ("（发起人自己的）" if e.owner_id == run.trigger_user_id else "")
            for e in exts
        ]
    return "\n".join(lines) if lines else "暂无可用的 Skill 或插件"


_PARTS = {
    "skills": "Skill",
    "commands": "命令",
    "agents": "子代理",
    "mcp_stdio": "本地 MCP",
    "mcp_remote": "远程 MCP",
    "lsp": "LSP",
    "hooks": "hooks",
}


def _parts_text(parts: dict | None) -> str:
    return "、".join(f"{_PARTS.get(k, k)} {v}" for k, v in (parts or {}).items()) or "无"


@tool("search_skills")
async def search_skills(state, run, args: dict) -> str:
    """Finds open-source skills on skills.sh for a described need."""
    from team_bot.extensions import search

    query = str(args.get("query") or "").strip()[:500]
    if not query:
        raise ToolError("需要 query：用一句话描述要找的能力")
    try:
        queries, hits = await search.find_skills(state, query, state.skill_searcher)
    except search.SearchError as exc:
        raise ToolError(f"搜索失败：{exc}") from exc
    if not hits:
        return f"没有找到匹配的 Skill（搜索词：{'、'.join(queries)}）"
    lines = [f"搜索词：{'、'.join(queries)}"] + [
        f"- {h['name']}（{h['installs']} 次安装）source={h['ref']} 页面：{h['page_url']}"
        for h in hits
    ]
    return "\n".join(lines)


async def _preview(state, source: str):
    from team_bot.extensions import store
    from team_bot.extensions.routes import preview_source

    source = source.strip()
    if not source or len(source) > 500:
        raise ToolError("需要 source：GitHub 地址、owner/repo@skill、npm 包名或 npx 命令")
    try:
        return await preview_source(state, source)
    except store.ExtensionError as exc:
        raise ToolError(f"无法读取 {source}：{exc}") from exc


def _choices_text(preview) -> str:
    lines = ["这个来源里有多个 Skill / 插件，请选一个，用它的 source 再调用："]
    lines += [
        f"- [{'插件' if c.kind == 'plugin' else 'Skill'}] {c.name}：{c.description[:150]}"
        f" source={c.source}"
        for c in preview.choices
    ]
    return "\n".join(lines)


def _installed_same(state, run, kind: str, name: str) -> str:
    with state.session_factory() as session:
        visible = Extension.visibility == "public"
        if run.trigger_user_id is not None:
            visible = or_(visible, Extension.owner_id == run.trigger_user_id)
        same = session.scalars(
            select(Extension).where(visible, Extension.kind == kind, Extension.name == name)
        ).all()
    return "、".join(f"id={e.id}" for e in same)


@tool("preview_extension")
async def preview_extension(state, run, args: dict) -> str:
    """Shows what installing a skill or plugin source would add; installs nothing."""
    p = await _preview(state, str(args.get("source") or ""))
    if p.choices:
        return _choices_text(p)
    scripts = [f.path for f in p.files if f.script]
    same = _installed_same(state, run, p.kind or "", p.name or "")
    lines = [
        f"类型：{'插件' if p.kind == 'plugin' else 'Skill'}",
        f"名称：{p.name}",
        f"描述：{p.description}",
        f"来源（已固定版本）：{p.source}",
        f"页面：{p.url}",
        f"内容：{_parts_text(p.components)}",
        "可用 harness：" + ("全部" if p.harnesses is None else "、".join(p.harnesses)),
        f"文件 {len(p.files)} 个" + (f"，其中脚本：{', '.join(scripts[:20])}" if scripts else ""),
    ]
    if same:
        lines.append(f"注意：系统里已经有同名的{p.kind}（{same}）")
    lines += [f"提示：{n}" for n in p.notes]
    if p.manifest:
        lines += ["清单内容（节选）：", p.manifest[:3000]]
    return "\n".join(lines)


def _meta_args(args: dict) -> dict:
    category = str(args.get("category") or "").strip()[:40] or "其他"
    visibility = args.get("visibility") or "public"
    if visibility not in ("public", "private"):
        raise ToolError("visibility 只能是 public 或 private")
    return {"category": category, "visibility": visibility}


@tool("install_extension")
async def install_extension(state, run, args: dict) -> str:
    """Posts a card that installs a skill or plugin from GitHub or npm on confirm."""
    p = await _preview(state, str(args.get("source") or ""))
    if p.choices:
        return _choices_text(p)
    data = {
        "mode": "install",
        "source": p.source,
        "url": p.url,
        "kind": p.kind,
        "name": p.name,
        "description": (p.description or "")[:1000],
        "components": p.components,
        "harnesses": p.harnesses,
        "scripts": [f.path for f in p.files if f.script][:50],
        "notes": p.notes,
    } | _meta_args(args)
    _post_draft(state, run, "extension", data)
    return _DRAFT_REPLY


#: Limits for a folder a bot hands over with ``create_extension``.
DRAFT_DIR_MAX = 50 * 1024 * 1024
DRAFT_DIR_FILES = 2000
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv"}


def drafts_root(home: Path) -> Path:
    """Where folders proposed by ``create_extension`` wait for confirmation."""
    return home / "drafts" / "extensions"


def _copy_folder(src: Path, dest: Path) -> None:
    """Copies regular files of ``src`` (no symlinks, no VCS or dependency folders)."""
    total = count = 0
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(part in _SKIP_DIRS for part in rel.parts) or path.is_symlink():
            continue
        if not path.is_file():
            continue
        total += path.stat().st_size
        count += 1
        if total > DRAFT_DIR_MAX or count > DRAFT_DIR_FILES:
            raise ToolError("目录太大（上限 50MB / 2000 个文件）")
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def _workspace_dir(run, raw: str) -> Path:
    roots = [Path(r).resolve() for r in (run.context.cwd, *run.context.writable_roots)]
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path(run.context.cwd) / path
    path = path.resolve()
    if not any(path.is_relative_to(root) for root in roots):
        raise ToolError("只能使用工作目录里的文件夹")
    if not path.is_dir():
        raise ToolError(f"文件夹不存在：{raw}")
    return path


@tool("create_extension")
async def create_extension(state, run, args: dict) -> str:
    """Posts a card that adds a skill or plugin written in the workspace on confirm."""
    from team_bot.extensions import compat, store
    from team_bot.extensions.routes import is_script

    src = _workspace_dir(run, str(args.get("path") or ""))
    meta = _meta_args(args)
    token = uuid.uuid4().hex
    dest = drafts_root(state.settings.home) / token
    try:
        _copy_folder(src, dest)
        manifest = store.read_manifest(dest)
        parts = compat.components(dest, manifest.kind)
    except store.ExtensionError as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise ToolError(f"不是有效的 Skill 或插件：{exc}") from exc
    except ToolError:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    data = {
        "mode": "create",
        "staged": token,
        "kind": manifest.kind,
        "name": manifest.name,
        "description": manifest.description[:1000],
        "components": parts,
        "harnesses": compat.supported_harnesses(manifest.kind, parts),
        "scripts": [f["path"] for f in store.file_tree(dest) if is_script(f["path"])][:50],
    } | meta
    _post_draft(state, run, "extension", data)
    return _DRAFT_REPLY


def _schedule_line(schedule, owner_name: str) -> str:
    from team_bot.schedules.service import next_run

    upcoming = next_run(schedule.cron, schedule.timezone) if schedule.enabled else None
    when = (
        upcoming.astimezone(_zone(schedule.timezone)).strftime("%m-%d %H:%M")
        if upcoming
        else "已暂停"
    )
    return (
        f"- id={schedule.id}「{schedule.description or schedule.instruction}」"
        f" cron={schedule.cron} {schedule.timezone}，下次 {when}，由 {owner_name} 指派"
    )


def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


@tool("create_schedule")
async def create_schedule(state, run, args: dict) -> str:
    """Schedules this bot to run an instruction in the current chat on a cron.

    The human who sent the triggering message becomes the assigner.
    """
    from team_bot.models import Schedule, User
    from team_bot.schedules.service import make_trigger, next_run

    if run.trigger_user_id is None:
        raise ToolError("只能在有人发起的对话中创建定时任务")
    cron = str(args.get("cron", "")).strip()
    timezone = str(args.get("timezone") or "Asia/Shanghai").strip()
    instruction = str(args.get("instruction", "")).strip()
    description = str(args.get("description", "")).strip()[:2000]
    if not instruction or len(instruction) > 8000:
        raise ToolError("缺少指令，或指令过长")
    try:
        make_trigger(cron, timezone)
    except ValueError as exc:
        raise ToolError(f"cron 或时区无效：{exc}") from exc
    with state.session_factory() as session:
        chat = session.get(Chat, run.chat_id)
        bot = session.get(Bot, run.bot_id)
        owner = session.get(User, run.trigger_user_id)
        schedule = Schedule(
            owner_id=owner.id,
            bot_id=bot.id,
            chat_id=chat.id,
            project_id=chat.project_id,
            description=description or instruction[:200],
            cron=cron,
            timezone=timezone,
            instruction=instruction,
        )
        session.add(schedule)
        session.commit()
        state.scheduler.sync(schedule)
        upcoming = next_run(cron, timezone)
        when = upcoming.astimezone(_zone(timezone)).strftime("%Y-%m-%d %H:%M") if upcoming else "—"
        post_message(
            session,
            state.hub,
            chat,
            kind="system",
            content=(
                f"{owner.display_name} 给 {bot.name} 安排了定时任务「{schedule.description}」"
                f"（{cron}，{timezone}），下次 {when}，结果发到本会话"
            ),
            meta={"schedule_id": schedule.id},
        )
        audit(
            session,
            "schedule.created",
            actor_id=owner.id,
            bot_id=bot.id,
            chat_id=chat.id,
            schedule_id=schedule.id,
        )
        session.commit()
        return f"已创建定时任务 id={schedule.id}，下次运行 {when}（{timezone}）"


@tool("list_schedules")
async def list_schedules(state, run, args: dict) -> str:
    """Lists this bot's scheduled tasks that deliver to the current chat."""
    from team_bot.models import Schedule, User

    with state.session_factory() as session:
        rows = session.scalars(
            select(Schedule)
            .where(Schedule.bot_id == run.bot_id, Schedule.chat_id == run.chat_id)
            .order_by(Schedule.id)
        ).all()
        lines = [
            _schedule_line(s, getattr(session.get(User, s.owner_id), "display_name", ""))
            for s in rows
        ]
    return "\n".join(lines) if lines else "本会话里你还没有定时任务"


@tool("cancel_schedule")
async def cancel_schedule(state, run, args: dict) -> str:
    """Deletes one of this bot's tasks in the current chat; only its assigner may."""
    from team_bot.models import Schedule

    try:
        schedule_id = int(args.get("schedule_id"))
    except (TypeError, ValueError) as exc:
        raise ToolError("schedule_id 无效") from exc
    with state.session_factory() as session:
        schedule = session.get(Schedule, schedule_id)
        if schedule is None or schedule.bot_id != run.bot_id or schedule.chat_id != run.chat_id:
            raise ToolError("本会话里没有这个定时任务")
        if schedule.owner_id != run.trigger_user_id:
            raise ToolError("只有指派这个任务的人才能取消它")
        label = schedule.description or schedule.instruction
        session.delete(schedule)
        chat = session.get(Chat, run.chat_id)
        post_message(session, state.hub, chat, kind="system", content=f"定时任务「{label}」已取消")
        audit(
            session,
            "schedule.deleted",
            actor_id=run.trigger_user_id,
            bot_id=run.bot_id,
            chat_id=run.chat_id,
            schedule_id=schedule_id,
        )
        session.commit()
    state.scheduler.remove(schedule_id)
    return f"已取消定时任务 id={schedule_id}"


# --- Meetings ---------------------------------------------------------------
#
# A user pastes a meeting invite link; the bot registers it, and once the
# meeting ends the server fetches the minutes (飞书妙记 for now), posts them as
# attachments and wakes the bot to report what it should do.


@tool("register_meeting")
async def register_meeting(state, run, args: dict) -> str:
    """Registers a meeting invite link so its minutes are fetched afterwards.

    The human who sent the link becomes the owner. For 飞书 meetings the server
    polls after the expected end and posts the 妙记 as attachments in this
    chat; other platforms are recorded but not auto-fetched yet.
    """
    from team_bot.meetings import service as meeting_service
    from team_bot.meetings.service import (
        PLATFORM_LABELS,
        extract_topic_from_note,
        fmt_time,
        is_feishu_calendar_share,
        parse_invite,
        parse_start,
        unwrap_invite_url,
    )
    from team_bot.meetings.service import (
        register_meeting as add,
    )

    if run.trigger_user_id is None:
        raise ToolError("只能在有人发起的对话中登记会议")
    url = unwrap_invite_url(str(args.get("invite_url", "")))
    if not url or len(url) > 500:
        raise ToolError("缺少会议邀请链接，或链接过长")
    duration_given = args.get("duration_minutes") not in (None, "")
    try:
        duration = int(args.get("duration_minutes") or 60)
    except (TypeError, ValueError) as exc:
        raise ToolError("duration_minutes 无效") from exc
    if not 5 <= duration <= 24 * 60:
        raise ToolError("duration_minutes 要在 5 到 1440 分钟之间")
    starts_raw = str(args.get("starts_at") or "").strip()
    starts_at = None
    if starts_raw:
        try:
            starts_at = parse_start(starts_raw)
        except ValueError as exc:
            raise ToolError(
                "starts_at 无效；用 ISO 8601（如 2026-11-15T15:00:00+08:00）"
                "或 2026-11-15 15:00 这样的写法"
            ) from exc
    note = str(args.get("note") or "").strip()[:500]
    topic = (str(args.get("topic") or "").strip() or extract_topic_from_note(note))[:300]
    platform, meeting_no, minute_token = parse_invite(url)
    if platform == "unknown":
        raise ToolError(
            "无法识别这个会议链接；支持飞书（vc.feishu.cn / 日程分享 / 妙记链接）、"
            "Zoom（zoom.us/j/…）和 Google Meet（meet.google.com/…）"
        )
    if platform != "feishu":
        label = PLATFORM_LABELS[platform]
        meeting = add(
            state,
            owner_id=run.trigger_user_id,
            bot_id=run.bot_id,
            chat_id=run.chat_id,
            invite_url=url,
            duration_minutes=duration,
            topic=topic,
            note=note,
            starts_at=starts_at,
        )
        return f"已登记 {label} 会议 id={meeting.id}，但该平台暂不支持自动拉取纪要，仅作记录"

    if is_feishu_calendar_share(url):
        resolved = await meeting_service.resolve_feishu_calendar_event(
            topic=topic,
            starts_at=starts_at,
        )
        if resolved and resolved.get("meeting_url"):
            url = resolved["meeting_url"]
            _, meeting_no, minute_token = parse_invite(url)
            if not topic and resolved.get("topic"):
                topic = resolved["topic"]
            if starts_at is None and resolved.get("starts_at") is not None:
                starts_at = resolved["starts_at"]
            if not duration_given and resolved.get("duration_minutes"):
                duration = resolved["duration_minutes"]
        else:
            raise ToolError(
                "未能在飞书日历里查到该日程关联的视频会议号"
                "（日程可能未开启视频会议或主机未登录飞书 CLI）；"
                "请直接发 vc.feishu.cn 的入会链接或妙记链接"
            )
    elif meeting_no and not topic and not state.settings.fake_harness:
        # Bare vc.feishu.cn/j/<no> link without topic: try a quick calendar lookup for the title.
        resolved = await meeting_service.resolve_feishu_calendar_event(
            starts_at=starts_at,
            meeting_no=meeting_no,
        )
        if resolved:
            if resolved.get("topic"):
                topic = resolved["topic"]
            if starts_at is None and resolved.get("starts_at") is not None:
                starts_at = resolved["starts_at"]
            if not duration_given and resolved.get("duration_minutes"):
                duration = resolved["duration_minutes"]

    if not meeting_no and not minute_token:
        raise ToolError("飞书链接里没有会议号；直接发 vc.feishu.cn 的入会链接或妙记链接")
    meeting = add(
        state,
        owner_id=run.trigger_user_id,
        bot_id=run.bot_id,
        chat_id=run.chat_id,
        invite_url=url,
        duration_minutes=duration,
        topic=topic,
        note=note,
        starts_at=starts_at,
    )
    with state.session_factory() as session:
        audit(
            session,
            "meeting.registered",
            actor_id=run.trigger_user_id,
            bot_id=run.bot_id,
            chat_id=run.chat_id,
            meeting_id=meeting.id,
        )
        session.commit()
    title_part = f"「{meeting.topic}」" if meeting.topic else ""
    if minute_token:
        return (
            f"已登记妙记链接 id={meeting.id}{title_part}，会议已结束的话马上就能拉到纪要；"
            "稍等片刻它会作为附件发到本会话"
        )
    return (
        f"已登记飞书会议 id={meeting.id}{title_part}（会议号 {meeting_no}），"
        f"时间 {fmt_time(meeting.starts_at)} ~ {fmt_time(meeting.ends_at)}；"
        "会议结束后妙记会作为附件自动发到本会话，届时请阅读并汇总需要你跟进的事项"
    )


@tool("fetch_meeting_minutes")
async def fetch_meeting_minutes(state, run, args: dict) -> str:
    """Checks one registered meeting now and fetches its minutes if ready."""
    from team_bot.meetings.service import check_meeting
    from team_bot.models import Meeting

    try:
        meeting_id = int(args.get("meeting_id"))
    except (TypeError, ValueError) as exc:
        raise ToolError("meeting_id 无效") from exc
    with state.session_factory() as session:
        meeting = session.get(Meeting, meeting_id)
        if meeting is None or meeting.bot_id != run.bot_id or meeting.chat_id != run.chat_id:
            raise ToolError("本会话里没有这个会议")
        if meeting.status == "done":
            return f"会议「{meeting.topic or meeting.meeting_no}」的纪要已经发到本会话了（附件里）"
        if meeting.status == "unsupported":
            raise ToolError("该平台暂不支持自动拉取纪要")
        if meeting.status == "failed":
            meeting.status = "pending"
            meeting.last_error = ""
            session.commit()
        status = meeting.status
    if status != "pending":
        return f"该会议当前状态是 {status}，不能拉取"
    result = await check_meeting(state, meeting_id)
    return result


@tool("list_meetings")
async def list_meetings(state, run, args: dict) -> str:
    """Lists this bot's registered meetings that deliver to the current chat."""
    from team_bot.meetings.service import meeting_line
    from team_bot.models import Meeting

    with state.session_factory() as session:
        rows = session.scalars(
            select(Meeting)
            .where(Meeting.bot_id == run.bot_id, Meeting.chat_id == run.chat_id)
            .order_by(Meeting.id)
        ).all()
        lines = [meeting_line(m) for m in rows]
    return "\n".join(lines) if lines else "本会话里你还没有登记过会议"


# --- Chat history -----------------------------------------------------------
#
# Bots get the same view of their chat as its human members: the whole history,
# including messages from before the bot joined or before a "new topic", and
# other bots' process (tool calls and reasoning). Private tools such as
# get_secret never have their input or output recorded, so they cannot leak.

#: Characters of each message shown in a listing.
_LIST_CHARS = 500
#: Most messages one listing returns.
_LIST_MAX = 50
#: Characters of a message's text returned by ``read_message``.
_READ_CHARS = 20000
#: Characters of reasoning returned by ``read_message``.
_READ_THINKING = 2000
#: Characters of each tool input or output returned by ``read_message``.
_READ_TOOL_IO = 800
_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _limit(args: dict, default: int = 20) -> int:
    try:
        return max(1, min(_LIST_MAX, int(args.get("limit") or default)))
    except (TypeError, ValueError) as exc:
        raise ToolError("limit 无效") from exc


def _message_id(args: dict, key: str) -> int | None:
    raw = args.get(key)
    if raw in (None, ""):
        return None
    try:
        return int(str(raw).lstrip("#"))
    except ValueError as exc:
        raise ToolError(f"{key} 无效") from exc


def _visible(run):
    """Messages of the turn's chat a bot may read: all but its own live reply."""
    from team_bot.models import Message

    return select(Message).where(Message.chat_id == run.chat_id, Message.id != run.message_id)


def _label(session, msg) -> str:
    """``#id 时间 发送者`` header of a message."""
    from team_bot.chats.service import sender_name

    when = msg.created_at.astimezone(_SHANGHAI).strftime("%m-%d %H:%M")
    head = f"#{msg.id} {when} {sender_name(session, msg)}"
    if msg.kind != "text":
        kinds = {"system": "系统消息", "recalled": "已撤回"}
        head += f"（{kinds.get(msg.kind, '卡片')}）"
    if msg.status == "streaming":
        head += "（正在回复）"
    return head


def _summary_line(session, msg) -> str:
    meta = msg.meta or {}
    text = " ".join(msg.content.split())
    if len(text) > _LIST_CHARS:
        text = text[:_LIST_CHARS] + f"…（共 {len(msg.content)} 字）"
    extras = []
    if meta.get("quote"):
        extras.append(f"引用 #{meta['quote'].get('id')}")
    if meta.get("attachments"):
        extras.append(f"{len(meta['attachments'])} 个附件")
    if meta.get("tools") or meta.get("thinking"):
        extras.append(f"处理过程 {len(meta.get('tools') or [])} 步")
    tail = f" [{'，'.join(extras)}]" if extras else ""
    return f"{_label(session, msg)}: {text or '（无文字）'}{tail}"


def _listing(session, rows: list, empty: str, more: str) -> str:
    if not rows:
        return empty
    lines = [_summary_line(session, m) for m in rows]
    lines.append(more + "；用 read_message 查看某条的全文、附件和处理过程。")
    return "\n".join(lines)


@tool("read_chat_history")
async def read_chat_history(state, run, args: dict) -> str:
    """Pages backwards through the current chat, oldest of the page first."""
    from team_bot.models import Message

    before = _message_id(args, "before_id")
    limit = _limit(args)
    with state.session_factory() as session:
        query = _visible(run)
        if before is not None:
            query = query.where(Message.id < before)
        rows = list(session.scalars(query.order_by(Message.id.desc()).limit(limit)))[::-1]
        if rows:
            earlier = session.scalar(
                select(func.count()).select_from(
                    _visible(run).where(Message.id < rows[0].id).subquery()
                )
            )
            more = (
                f"更早还有 {earlier} 条，继续翻用 before_id={rows[0].id}"
                if earlier
                else "已经到会话开头"
            )
        else:
            more = ""
        return _listing(session, rows, "这之前没有消息了", more)


@tool("search_chat")
async def search_chat(state, run, args: dict) -> str:
    """Finds messages of the current chat containing every keyword, newest first."""
    from team_bot.models import Message

    words = str(args.get("query", "")).split()
    if not words:
        raise ToolError("query 不能为空")
    limit = _limit(args)
    with state.session_factory() as session:
        query = _visible(run)
        for word in words[:5]:
            escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.where(Message.content.ilike(f"%{escaped}%", escape="\\"))
        rows = list(session.scalars(query.order_by(Message.id.desc()).limit(limit + 1)))
        more = "可能还有更早的匹配，换更具体的关键词" if len(rows) > limit else "没有更多匹配"
        return _listing(
            session, rows[:limit][::-1], f"没有找到包含「{' '.join(words)}」的消息", more
        )


@tool("read_message")
async def read_message(state, run, args: dict) -> str:
    """Returns one message of the current chat in full, with its process."""
    from team_bot.chats.runner import _private
    from team_bot.models import Message

    message_id = _message_id(args, "message_id")
    if message_id is None:
        raise ToolError("message_id 不能为空")
    with state.session_factory() as session:
        msg = session.scalar(_visible(run).where(Message.id == message_id))
        if msg is None:
            raise ToolError(f"本会话里没有消息 #{message_id}")
        meta = msg.meta or {}
        body = msg.content.strip() or "（无文字）"
        if len(body) > _READ_CHARS:
            body = body[:_READ_CHARS] + "…（内容过长，已截断）"
        parts = [f"{_label(session, msg)}:\n{body}"]
        if quote := meta.get("quote"):
            parts.append(f"[引用了 #{quote.get('id')}，可再用 read_message 查看]")
        ids = [a["id"] for a in meta.get("attachments", []) if "id" in a]
        if ids:
            rows = session.scalars(select(Attachment).where(Attachment.id.in_(ids)))
            parts.append("附件：\n" + "\n".join(f"- {a.filename}: {a.path}" for a in rows))
        if thinking := (meta.get("thinking") or "").strip():
            if len(thinking) > _READ_THINKING:
                thinking = thinking[:_READ_THINKING] + "…"
            parts.append(f"思考过程（节选）：\n{thinking}")
        steps = []
        for i, step in enumerate(meta.get("tools") or [], 1):
            name = step.get("name", "?")
            status = {True: "成功", False: "失败"}.get(step.get("ok"), "未完成")
            line = f"{i}. {name}（{status}）"
            if not _private(name):
                for key, title in (("input", "输入"), ("output", "输出")):
                    value = str(step.get(key) or "").strip()
                    if value:
                        if len(value) > _READ_TOOL_IO:
                            value = value[:_READ_TOOL_IO] + "…"
                        line += f"\n   {title}：{value}"
            steps.append(line)
        if steps:
            parts.append("处理过程：\n" + "\n".join(steps))
        if error := meta.get("error"):
            parts.append(f"出错：{error}")
        return "\n\n".join(parts)


# --- Long-term memory -------------------------------------------------------
#
# Group chats automatically share project-level memory; personal DMs get
# private (user, bot) memory. Tools are strictly confined to the current
# chat's scope so bots can never read or mutate another scope.


def _run_memory_scope(session, run):
    from team_bot.memories.service import scope_for_chat

    chat = session.get(Chat, run.chat_id)
    scope = scope_for_chat(session, chat) if chat else None
    if scope is None:
        raise ToolError("当前会话没有可用的记忆空间")
    return scope


def _memory_id(args: dict) -> int:
    raw = args.get("memory_id")
    if raw in (None, ""):
        raise ToolError("需要 memory_id")
    try:
        return int(str(raw).lstrip("#"))
    except ValueError as exc:
        raise ToolError("memory_id 无效") from exc


@tool("list_memories")
async def list_memories_tool(state, run, args: dict) -> str:
    """Lists or searches memories in the current chat's scope."""
    from team_bot.memories.service import format_entry, scope_label, search_memories

    query = str(args.get("query") or "").strip()
    with state.session_factory() as session:
        scope = _run_memory_scope(session, run)
        items = search_memories(session, scope, query)
        label = scope_label(session, scope)
        if not items:
            return f"{label}里没有匹配的记忆" if query else f"{label}目前为空"
        lines = [f"{label}（共 {len(items)} 条）："]
        size = 0
        for item in items:
            line = format_entry(item)
            if size + len(line) > 20000:
                lines.append(f"…（还有 {len(items) - len(lines) + 1} 条未展开，请用关键词筛选）")
                break
            lines.append(line)
            size += len(line)
        return "\n".join(lines)


@tool("save_memory")
async def save_memory_tool(state, run, args: dict) -> str:
    """Creates or updates (by title) a memory in the current chat's scope."""
    from team_bot.memories.service import (
        MemoryLimitError,
        notify_memory_updated,
        save_memory,
    )

    title = str(args.get("title") or "").strip()
    content = str(args.get("content") or "").strip()
    category = str(args.get("category") or "").strip()
    if not title:
        raise ToolError("缺少记忆标题 title")
    if not content:
        raise ToolError("缺少记忆内容 content")
    with state.session_factory() as session:
        scope = _run_memory_scope(session, run)
        try:
            mem, created = save_memory(
                session,
                scope,
                title=title,
                content=content,
                category=category,
                source="bot",
                user_id=run.trigger_user_id,
                bot_id=run.bot_id,
                chat_id=run.chat_id,
            )
        except ValueError as exc:
            raise ToolError(f"记忆参数无效：{exc}") from exc
        except MemoryLimitError as exc:
            raise ToolError(
                f"{exc}，请先用 update_memory 合并或用 delete_memory 清理旧记忆"
            ) from exc
        session.commit()
        notify_memory_updated(session, state.hub, scope, chat_id=run.chat_id)
        kind = "项目记忆" if scope.scope == "project" else "个人记忆"
        verb = "已保存到" if created else "已更新同名"
        return f"{verb}{kind}：#{mem.id} {mem.title}"


@tool("update_memory")
async def update_memory_tool(state, run, args: dict) -> str:
    """Updates an existing memory entry in the current chat's scope."""
    from team_bot.memories.service import notify_memory_updated, update_memory
    from team_bot.models import Memory

    mid = _memory_id(args)
    content = str(args.get("content") or "").strip()
    title = str(args["title"]).strip() if args.get("title") is not None else None
    category = str(args["category"]).strip() if args.get("category") is not None else None
    if not content and not title:
        raise ToolError("需要提供新的 content 或 title")
    with state.session_factory() as session:
        scope = _run_memory_scope(session, run)
        mem = session.get(Memory, mid)
        if mem is None or not scope.matches(mem):
            raise ToolError(f"当前记忆空间里没有记忆 #{mid}")
        try:
            update_memory(
                session,
                mem,
                title=title or None,
                content=content or None,
                category=category,
                source="bot",
                user_id=run.trigger_user_id,
                bot_id=run.bot_id,
                chat_id=run.chat_id,
            )
        except ValueError as exc:
            raise ToolError(f"记忆参数无效：{exc}") from exc
        session.commit()
        notify_memory_updated(session, state.hub, scope, chat_id=run.chat_id)
        return f"已更新记忆 #{mem.id} {mem.title}"


@tool("delete_memory")
async def delete_memory_tool(state, run, args: dict) -> str:
    """Deletes a memory entry in the current chat's scope."""
    from team_bot.memories.service import delete_memory, notify_memory_updated
    from team_bot.models import Memory

    mid = _memory_id(args)
    with state.session_factory() as session:
        scope = _run_memory_scope(session, run)
        mem = session.get(Memory, mid)
        if mem is None or not scope.matches(mem):
            raise ToolError(f"当前记忆空间里没有记忆 #{mid}")
        title = mem.title
        delete_memory(session, mem)
        session.commit()
        notify_memory_updated(session, state.hub, scope, chat_id=run.chat_id)
        return f"已删除记忆 #{mid}（{title}）"
