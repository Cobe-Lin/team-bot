"""Stdio MCP server that bots launch to reach team-bot tools.

Run as ``python -m team_bot.mcp_proxy`` with ``TEAM_BOT_URL`` and
``TEAM_BOT_RUN_TOKEN`` set; each tool call is forwarded to the server, which
applies approvals and auditing. Calls may block for as long as a human takes
to approve, so there is no request timeout.
"""

import os

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

server = MCPServer("team-bot")


async def _forward(tool: str, args: dict) -> str:
    base = os.environ["TEAM_BOT_URL"].rstrip("/")
    headers = {"Authorization": f"Bearer {os.environ['TEAM_BOT_RUN_TOKEN']}"}
    try:
        async with httpx.AsyncClient(timeout=None) as client:
            resp = await client.post(f"{base}/api/internal/mcp/{tool}", json=args, headers=headers)
    except httpx.HTTPError as exc:
        raise ToolError(f"连不上 team-bot 服务（{base}）：{exc!r}") from exc
    try:
        data = resp.json() if resp.content else {}
    except ValueError as exc:
        raise ToolError(f"{base} 返回的不是 team-bot 响应（HTTP {resp.status_code}）") from exc
    if resp.status_code != 200 or "error" in data:
        raise ToolError(data.get("error") or data.get("detail") or f"HTTP {resp.status_code}")
    return data["text"]


@server.tool()
async def get_secret(name: str) -> str:
    """Reads a sensitive environment variable bound to you. Requires human approval."""
    return await _forward("get_secret", {"name": name})


@server.tool()
async def send_file(path: str, filename: str | None = None) -> str:
    """Shows a file from your working directory in the chat, attached to this reply.

    Use it to deliver images, videos, charts, screenshots or documents you made,
    instead of pasting a local path the user cannot open. ``path`` may be
    relative to the working directory; ``filename`` renames it for display.
    """
    return await _forward("send_file", {"path": path, "filename": filename})


@server.tool()
async def send_email(to: list[str], subject: str, body: str) -> str:
    """Sends a plain-text email as this bot. Requires human approval."""
    return await _forward("send_email", {"to": to, "subject": subject, "body": body})


@server.tool()
async def draft_bot(
    name: str,
    description: str,
    harness: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    extension_ids: list[int] | None = None,
    schedules: list[dict] | None = None,
) -> str:
    """Proposes a NEW bot as a draft card; it is created once the user confirms.

    To change a bot that already exists, use ``update_bot`` instead. ``harness``
    defaults to claude. ``extension_ids`` are ids from ``list_extensions``.

    Put every recurring task the user asked for in ``schedules``; they are
    shown on the card and created with the bot, delivering to the user's DM
    with it. Each item: ``cron`` (five-field crontab in ``timezone``),
    ``instruction`` (the full, self-contained prompt the bot gets on each
    run), ``description`` (the user's wording) and optional ``timezone``
    (IANA, default Asia/Shanghai).
    """
    args = {"name": name, "description": description, "harness": harness}
    args |= {"model": model, "effort": effort, "extension_ids": extension_ids}
    args |= {"schedules": schedules}
    return await _forward("draft_bot", args)


@server.tool()
async def update_bot(
    bot_id: int,
    description: str | None = None,
    name: str | None = None,
    harness: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    extension_ids: list[int] | None = None,
    schedules: list[dict] | None = None,
) -> str:
    """Modifies an existing bot: posts a card that updates it in place on confirm.

    Get ``bot_id`` from ``list_my_bots`` and the current persona from
    ``get_bot``. Pass the full new ``description``; fields left as ``None``
    keep their current values. ``extension_ids`` replaces the mounted list.
    ``schedules`` (same shape as in ``draft_bot``) are added as new tasks.
    """
    args = {"bot_id": bot_id, "name": name, "description": description, "harness": harness}
    args |= {"model": model, "effort": effort, "extension_ids": extension_ids}
    args |= {"schedules": schedules}
    return await _forward("update_bot", args)


@server.tool()
async def get_self() -> str:
    """Shows your own configuration: persona, harness, model, effort and mounted skills.

    Call it before ``update_self``. Only works when the person talking to you
    may edit you; otherwise it says who can.
    """
    return await _forward("get_self", {})


@server.tool()
async def update_self(
    description: str | None = None,
    name: str | None = None,
    harness: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    extension_ids: list[int] | None = None,
    schedules: list[dict] | None = None,
) -> str:
    """Improves yourself: posts a card that updates your own configuration on confirm.

    Use it when the user asks you to change how you work (persona, reply style,
    rules, model, skills, recurring tasks). Read your current persona with
    ``get_self`` first and pass the full revised ``description``, keeping what
    the user did not ask to change. Fields left as ``None`` stay as they are;
    ``extension_ids`` replaces the mounted list (see ``list_extensions``);
    ``schedules`` (same shape as in ``draft_bot``) are added as new tasks.
    Nothing changes until the user confirms the card.
    """
    args = {"name": name, "description": description, "harness": harness}
    args |= {"model": model, "effort": effort, "extension_ids": extension_ids}
    args |= {"schedules": schedules}
    return await _forward("update_self", args)


@server.tool()
async def list_my_bots() -> str:
    """Lists the bots the user you are talking to may edit, with their ids."""
    return await _forward("list_my_bots", {})


@server.tool()
async def get_bot(bot_id: int) -> str:
    """Returns one editable bot's full configuration, including its whole persona."""
    return await _forward("get_bot", {"bot_id": bot_id})


@server.tool()
async def list_extensions() -> str:
    """Lists installed skills and plugins the requester can mount, with ids.

    Plugins that only some harnesses can load are marked with those harnesses.
    """
    return await _forward("list_extensions", {})


@server.tool()
async def search_skills(query: str) -> str:
    """Searches the open-source skill index skills.sh for a described need.

    Returns candidates with install counts; each ``source`` can be passed to
    ``preview_extension`` or ``install_extension``. Installs nothing.
    """
    return await _forward("search_skills", {"query": query})


@server.tool()
async def preview_extension(source: str) -> str:
    """Shows what a skill or plugin source contains, without installing it.

    ``source`` is a GitHub URL, ``owner/repo``, ``owner/repo@skill``, a
    skills.sh link, an ``npx skills add`` / npm install command or an npm
    package name. Reports kind, components (skills, commands, MCP servers,
    agents, hooks), which harnesses can use it, scripts and the manifest.
    When the source holds several skills or plugins it lists them instead.
    """
    return await _forward("preview_extension", {"source": source})


@server.tool()
async def install_extension(source: str, category: str = "其他", visibility: str = "public") -> str:
    """Posts a card that installs a skill or plugin once a human confirms it.

    Args:
        source: Same forms as ``preview_extension``; preview first and pass
            one specific skill or plugin.
        category: Market category, e.g. 开发、文档、设计、数据、效率.
        visibility: ``public`` (everyone can mount it) or ``private``.
    """
    args = {"source": source, "category": category, "visibility": visibility}
    return await _forward("install_extension", args)


@server.tool()
async def create_extension(path: str, category: str = "其他", visibility: str = "public") -> str:
    """Posts a card that adds a skill or plugin you wrote, once a human confirms it.

    ``path`` is a folder in your working directory holding either a
    ``SKILL.md`` (with ``name`` and ``description`` front matter) or a Claude
    Code plugin (``.claude-plugin/plugin.json``). The folder is copied when
    the card is posted, so later edits need a new card.
    """
    args = {"path": path, "category": category, "visibility": visibility}
    return await _forward("create_extension", args)


@server.tool()
async def create_schedule(
    cron: str, instruction: str, description: str = "", timezone: str = "Asia/Shanghai"
) -> str:
    """Schedules yourself to run ``instruction`` in this chat on a cron.

    Use when someone asks you to do something on a recurring or future time
    ("每个工作日 9 点…", "明天下午 3 点提醒…"). The requester becomes the
    assigner, and each run's reply is posted to this chat.

    Args:
        cron: Five-field crontab (minute hour day month weekday) in ``timezone``.
        instruction: Full, self-contained prompt you will receive on each run.
        description: The requester's wording, shown in your schedule list.
        timezone: IANA zone; keep the default unless the requester says otherwise.
    """
    args = {"cron": cron, "instruction": instruction, "description": description}
    return await _forward("create_schedule", {**args, "timezone": timezone})


@server.tool()
async def list_schedules() -> str:
    """Lists your scheduled tasks that post to this chat, with their ids."""
    return await _forward("list_schedules", {})


@server.tool()
async def cancel_schedule(schedule_id: int) -> str:
    """Cancels one of your scheduled tasks in this chat; only its assigner may."""
    return await _forward("cancel_schedule", {"schedule_id": schedule_id})


@server.tool()
async def read_chat_history(before_id: int | None = None, limit: int = 20) -> str:
    """Reads earlier messages of the current chat, like scrolling up.

    Covers the whole chat, including what was said before you joined or before
    a new topic. Returns up to ``limit`` (max 50) messages older than
    ``before_id`` (default: the newest), oldest first, each as
    ``#id time sender: text``; long texts are shortened. Call again with the
    returned ``before_id`` to keep going back.
    """
    return await _forward("read_chat_history", {"before_id": before_id, "limit": limit})


@server.tool()
async def search_chat(query: str, limit: int = 20) -> str:
    """Finds messages of the current chat containing all the given keywords.

    ``query`` is space-separated keywords (case-insensitive substring match).
    Use it to locate an earlier request, decision, file or link by name.
    """
    return await _forward("search_chat", {"query": query, "limit": limit})


@server.tool()
async def read_message(message_id: int) -> str:
    """Reads one message of the current chat in full.

    Includes its quote, attachments (with local paths), and for bot replies
    the process: tool calls with their input and output, and reasoning.
    """
    return await _forward("read_message", {"message_id": message_id})


if __name__ == "__main__":
    server.run()
