"""Builds the harness turn for a bot member: cwd, persona, env and resume."""

import hashlib
from dataclasses import dataclass, field
from importlib.util import find_spec
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.accounts.service import account_env, account_for
from team_bot.bots.service import get_api_key
from team_bot.chats import worktree
from team_bot.chats.worktree import Worktree
from team_bot.crypto import Cipher
from team_bot.db import utcnow
from team_bot.envvars.service import bound_env_vars, decrypt_value
from team_bot.extensions.service import mounted, plugin_dirs, plugin_mcp, skills_prompt
from team_bot.harness.base import McpServerSpec
from team_bot.memories.service import (
    list_memories,
    memory_digest,
    memory_prompt_section,
    memory_update_snapshot,
    scope_for_chat,
)
from team_bot.models import Bot, Chat, ChatMember, Project, Repo

API_KEY_ENV = {
    "claude": "ANTHROPIC_API_KEY",
    "codex": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "antigravity": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}
"""Environment variable each harness reads its API key from."""

# Resumed harness sessions keep the tool schemas they loaded, so a session
# started before the team-bot tools changed would keep calling the old ones.
# Folding this digest into the session key starts a fresh session instead.
TOOLSET_DIGEST = hashlib.sha256(
    Path(find_spec("team_bot.mcp_proxy").origin).read_bytes()
).hexdigest()[:12]


@dataclass
class TurnContext:
    """Static inputs of a turn, resolved from the database.

    Attributes:
        cwd: Working directory for the agent.
        writable_roots: Extra writable directories (multi-repo groups).
        system_prompt: Persona and chat information.
        env: Non-sensitive environment variables plus the bot's API key or
            harness account credentials.
        secret_names: Sensitive variables reachable through ``get_secret``.
        resume: Native session to continue, if still valid.
        driver_key: ``harness@toolset:cwd`` identifying the session's validity.
        plugins: Plugin directories for Claude Code (mounted plugins plus a
            synthetic plugin bundling mounted skills).
        skills_prompt: Skill listing appended to the prompt for harnesses that
            cannot load plugins.
        plugin_mcp: Local MCP servers of mounted plugins, passed to harnesses
            that cannot load plugins.
        persona_digest: Hash of what defines the bot (name, role, skills),
            leaving out per-turn details such as the current time.
        memory_digest: Hash of the chat's current memory entries, so resumed
            ACP sessions know when to receive a fresh snapshot.
        memory_snapshot: Concise memory update text for resumed ACP sessions.
    """

    cwd: str
    writable_roots: list[str] = field(default_factory=list)
    system_prompt: str = ""
    env: dict[str, str] = field(default_factory=dict)
    secret_names: list[str] = field(default_factory=list)
    resume: str | None = None
    driver_key: str = ""
    plugins: list[str] = field(default_factory=list)
    skills_prompt: str = ""
    plugin_mcp: list[McpServerSpec] = field(default_factory=list)
    persona_digest: str = ""
    memory_digest: str = ""
    memory_snapshot: str = ""


def persona_digest(bot: Bot, skills: str) -> str:
    """Hashes the parts of the persona a user edits when optimizing a bot."""
    raw = "\0".join([bot.name, bot.description or "", skills])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def resolve_cwd(home: Path, chat: Chat, project: Project | None, repos: list[Repo]) -> tuple:
    """Returns ``(cwd, writable_roots)`` following the design's directory rules.

    * DM without project: a private scratch workspace per chat.
    * Project root when no repo (or several repos) are bound; several repos are
      added as writable roots.
    * The repo itself when exactly one is bound.
    """
    if project is None:
        path = home / "workspaces" / f"chat-{chat.id}"
        path.mkdir(parents=True, exist_ok=True)
        return str(path), []
    if len(repos) == 1:
        return repos[0].path, []
    Path(project.path).mkdir(parents=True, exist_ok=True)
    return project.path, [r.path for r in repos]


def worktree_cwd(home: Path, chat_id: int, bot_id: int, trees: list[Worktree]) -> tuple:
    """Returns ``(cwd, writable_roots)`` for a bot working in its own worktrees.

    One worktree is the working directory itself; several sit side by side in
    the bot's worktree folder, which becomes the working directory. Each
    repo's git directory is writable too, since commits made in a worktree
    are stored there.
    """
    git_dirs = list(dict.fromkeys(t.git_dir for t in trees))
    if len(trees) == 1:
        return str(trees[0].path), git_dirs
    return str(worktree.member_dir(home, chat_id, bot_id)), [
        *(str(t.path) for t in trees),
        *git_dirs,
    ]


def build_context(
    session: Session, cipher: Cipher, home: Path, chat: Chat, member: ChatMember
) -> TurnContext:
    """Resolves everything static about a bot's next turn in ``chat``."""
    bot = session.get(Bot, member.bot_id)
    project = session.get(Project, chat.project_id) if chat.project_id else None
    repos: list[Repo] = []
    if project and member.repo_ids:
        repos = list(
            session.scalars(
                select(Repo).where(Repo.id.in_(member.repo_ids), Repo.project_id == project.id)
            )
        )
    trees: list[Worktree] = []
    if member.worktree and repos:
        trees = worktree.ensure(home, chat.id, bot.id, repos)
        cwd, roots = worktree_cwd(home, chat.id, bot.id, trees)
    else:
        cwd, roots = resolve_cwd(home, chat, project, repos)

    env: dict[str, str] = {}
    secrets: list[str] = []
    for var in bound_env_vars(session, bot, member, chat.project_id):
        if var.sensitive:
            secrets.append(var.name)
        else:
            env[var.name] = decrypt_value(cipher, var)
    driver_key = f"{bot.harness}@{TOOLSET_DIGEST}:{cwd}"
    key = get_api_key(cipher, bot)
    if key and bot.harness in API_KEY_ENV:
        env[API_KEY_ENV[bot.harness]] = key
    elif account := account_for(session, bot):
        env.update(account_env(cipher, home, account))
        if "CODEX_HOME" in env or "ZCODE_HOME" in env or "TEAM_BOT_ANTIGRAVITY_DIR" in env:
            # Codex, ZCode and Antigravity store sessions in the account's home,
            # so another account cannot resume them; the new session gets the chat history.
            driver_key += f"#account-{account.id}"
    resume = member.driver_session if member.driver_key == driver_key else None
    exts = mounted(session, bot)
    skills = skills_prompt(home, exts)
    mem_scope = scope_for_chat(session, chat)
    mem_items = list_memories(session, mem_scope) if mem_scope else []
    mem_section = memory_prompt_section(session, mem_scope, mem_items) if mem_scope else ""
    mem_digest = memory_digest(mem_items)
    mem_snapshot = memory_update_snapshot(mem_scope, mem_items) if mem_scope else ""
    return TurnContext(
        cwd=cwd,
        writable_roots=roots,
        system_prompt=system_prompt(
            session, bot, chat, project, repos, secrets, trees, memory_section=mem_section
        ),
        env=env,
        secret_names=sorted(secrets),
        resume=resume,
        driver_key=driver_key,
        plugins=plugin_dirs(home, exts),
        skills_prompt=skills,
        plugin_mcp=plugin_mcp(home, exts, env),
        persona_digest=persona_digest(bot, skills),
        memory_digest=mem_digest,
        memory_snapshot=mem_snapshot,
    )


SHANGHAI = ZoneInfo("Asia/Shanghai")

OPENUI_GUIDE = (Path(__file__).with_name("openui_prompt.md")).read_text(encoding="utf-8")
"""OpenUI Lang reference, generated by ``web/scripts/gen-openui-prompt.mjs``."""

VISUALIZATION = (
    "## 数据可视化\n回复里有统计数字、对比、趋势、占比或排名时（例如数据分析、周报、指标汇总），"
    "用一个 ```openui-lang 代码块把数据画出来，聊天界面会把它渲染成图表、表格和指标卡片。"
    "纯文字能说清的简单问答不要画。\n"
    "图和文字要融为一体，不要各说一遍：\n"
    "- 代码块外的文字只写图表表达不了的东西：开头一两句结论，必要时结尾一两句建议或下一步。"
    "不要在文字里再列一遍图表里的数字、明细或排名，也不要另写 Markdown 表格或列表重复同样的数据。\n"
    "- 对某张图的解读写进代码块，紧挨着那张图：用 CardHeader 的副标题点出这张图的要点，"
    "或在图下面放一个 TextCallout / TextContent 写一两句发现（例如“周五是峰值，比周均高 30%”）。\n"
    "- 一个回复一般只放一个代码块；内容多时在代码块里按"
    "“指标卡 → 图表 + 解读 → 明细表”从上到下排。\n"
    "先算好数字再画：代码块里只能写字面值，不能引用文件或变量。"
    "很多人用手机看，图表从上到下排（root 用默认的纵向 Stack），不要并排放两个图表。\n"
    "好的回复长这样：\n"
    "本周新增用户 1,204，比上周多 12%，主要靠周五的活动拉动。\n"
    "```openui-lang\n"
    "root = Stack([kpis, trend, note])\n"
    'kpis = OverviewCardBlock([OverviewCardItem("users", Text("text", "新增用户"), '
    'MetricIndicatorInline("1,204", "较上周", {direction: "up", value: 12}))])\n'
    'trend = Card([CardHeader("每日新增", "周五活动当天达到峰值 314"), '
    'LineChart(["周一", "周二", "周三", "周四", "周五"], '
    '[Series("新增", [180, 210, 260, 240, 314])])])\n'
    'note = TextCallout("info", "建议", "下周把活动挪到周三，验证是否能拉平周中低谷")\n'
    "```\n"
    "（文字只有一句结论，数字都在图里，解读写在图的副标题和提示框里。）\n\n"
    "代码块的写法如下（组件名和参数顺序必须严格照抄，不认识的组件不会显示）。\n\n" + OPENUI_GUIDE
)


def system_prompt(
    session: Session,
    bot: Bot,
    chat: Chat,
    project: Project | None,
    repos: list[Repo],
    secrets: list[str],
    trees: list[Worktree] | None = None,
    *,
    memory_section: str = "",
) -> str:
    """Composes the persona prompt appended to the CLI's own system prompt."""
    parts = [f"你是「{bot.name}」，一个在 team-bot 平台上与人协作的 Bot。"]
    if bot.description.strip():
        parts.append(f"## 你的角色与职责\n{bot.description.strip()}")
    if chat.kind == "group":
        info = f"你在群聊「{chat.title}」中。消息以「发送者: 内容」格式给出；只回复与你相关的内容。"
    else:
        info = "你在与用户私聊。"
    info += (
        "\n消息里「[引用 X 的消息] … [引用结束]」之间是发送者引用的原消息，回复时结合它理解请求。"
    )
    if project:
        info += f"\n所属项目：{project.name}（{project.path}）"
    if trees:
        info += (
            f"\n你有自己的独立工作区（git worktree），在分支 {trees[0].branch} 上工作："
            + "、".join(f"{t.repo.name}（{t.path}）" for t in trees)
            + "。只在这些工作区里改代码并提交到这个分支，不要改主仓库目录"
            + "（"
            + "、".join(t.repo.path for t in trees)
            + "），也不要切换分支；"
            "群里其他 Bot 可能同时在改同一个仓库，合并回主分支前先确认。"
        )
    elif repos:
        info += "\n可操作的仓库：" + "、".join(f"{r.name}（{r.path}）" for r in repos)
    parts.append(f"## 会话信息\n{info}")
    if memory_section:
        parts.append(memory_section)
    parts.append(
        "## 查看聊天记录\n你看到的只是发给你的新消息。缺少上下文时（比如有人说「按上面说的」"
        "「帮他看看」、提到你没见过的文件或结论，或者你是中途被叫进来的），"
        "先用 team-bot MCP 的工具像翻聊天记录一样自己找，不要猜，也不要急着反问："
        "search_chat 按关键词查找，read_chat_history 往前翻页，"
        "read_message 查看某条消息的全文、附件以及其他 Bot 的处理过程（调用了哪些工具、结果如何）。"
        "找到需要的信息就开工；翻过之后仍然不清楚，再向对方确认。"
    )
    parts.append(
        "## 定时任务\n有人让你在将来某个时间或周期性地做事时，调用 team-bot MCP 的"
        " create_schedule 工具（cron 五段式，默认 Asia/Shanghai 时区；instruction 要写成"
        "到时你能独立执行的完整指令），每次运行的结果会发到当前会话。"
        "查看或取消用 list_schedules / cancel_schedule。"
        f"\n当前时间：{utcnow().astimezone(SHANGHAI):%Y-%m-%d %H:%M %A}（Asia/Shanghai）"
    )
    parts.append(
        "## 会议纪要\n有人发来会议链接或飞书日程分享（如「参加下这个会议」「帮我记下这个会」）"
        "让你参会、要会议纪要或会后跟进时：\n"
        "- 这是**轻量登记动作**，优先级高于人设里的需求审查、方案调研或代码排查流程："
        "不要提前翻历史聊天、不要搜云盘/读飞书文档/查代码库、"
        "不要读 lark-calendar / lark-meeting 等 Skill 文档，"
        "也不要在登记前发长篇提问清单；\n"
        "- 直接从用户消息中提取 `invite_url`、`topic`（会议或日程主题，务必传给日历展示）、"
        "`starts_at`（如 `2026-11-15 15:00`，没说或已开始可不传）和 `duration_minutes`"
        "（可按起止时间算出，未知默认 60），"
        "立即调用一次 team-bot MCP 的 `register_meeting` 工具；该工具已原生支持飞书视频会议链接、"
        "妙记链接以及日程分享链接（`feishu.cn/calendar/share?token=...`，服务端会自动解析会议号）；\n"
        "- 登记成功后用 2～3 句话简洁确认主题、时间与会议号即可，"
        "等会议结束后妙记附件自动发到本会话时再展开阅读、总结和后续跟进。\n"
        "- 手动催取用 `fetch_meeting_minutes`，查看已登记的会议用 `list_meetings`。"
    )
    parts.append(
        "## 发送文件\n要把你生成的图片、视频、图表或文档给用户看，调用 team-bot MCP 的"
        " send_file 工具（路径相对工作目录），文件会作为附件显示在你这条回复里；"
        "不要只贴本地路径，用户打不开。"
    )
    parts.append(
        "## 优化自己\n用户明确让你修改自身配置时（比如「改一下你的人设」「换个模型」"
        "「加上某个 Skill」；如果只是记住个人偏好或项目规范约定，优先用上面的记忆工具即可），"
        "先用 team-bot MCP 的 get_self 查看当前配置，在原人设上修改、保留用户没提到的内容，"
        "把完整的新人设传给 update_self。"
        "它会生成一张确认卡片，用户确认后从下一轮对话起生效；没确认前不要说已经改好了。"
        "只有你的所有者（或在所有者允许编辑时的其他用户）能修改你，工具会告诉你该找谁。"
    )
    parts.append(VISUALIZATION)
    if secrets:
        parts.append(
            "## 敏感变量\n以下变量不在环境中，需要时调用 team-bot MCP 的 get_secret 工具"
            "（需人工审批）：" + "、".join(secrets)
        )
    return "\n\n".join(parts)
