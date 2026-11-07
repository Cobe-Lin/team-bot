"""Stdio MCP server that bots launch to reach team-bot tools.

Run as ``python -m team_bot.mcp_proxy`` with ``TEAM_BOT_URL`` and
``TEAM_BOT_RUN_TOKEN`` set; each tool call is forwarded to the server, which
applies approvals and auditing. Calls may block for as long as a human takes
to approve, so there is no request timeout.
"""

import os

import httpx
from mcp.server.fastmcp import FastMCP

server = FastMCP("team-bot")


async def _forward(tool: str, args: dict) -> str:
    url = os.environ["TEAM_BOT_URL"].rstrip("/") + f"/api/internal/mcp/{tool}"
    headers = {"Authorization": f"Bearer {os.environ['TEAM_BOT_RUN_TOKEN']}"}
    async with httpx.AsyncClient(timeout=None) as client:
        resp = await client.post(url, json=args, headers=headers)
    data = resp.json() if resp.content else {}
    if resp.status_code != 200 or "error" in data:
        raise RuntimeError(data.get("error") or data.get("detail") or f"HTTP {resp.status_code}")
    return data["text"]


@server.tool()
async def get_secret(name: str) -> str:
    """Reads a sensitive environment variable bound to you. Requires human approval."""
    return await _forward("get_secret", {"name": name})


@server.tool()
async def send_email(to: list[str], subject: str, body: str) -> str:
    """Sends a plain-text email as this bot. Requires human approval."""
    return await _forward("send_email", {"to": to, "subject": subject, "body": body})


@server.tool()
async def draft_bot(
    name: str,
    description: str,
    harness: str = "claude",
    model: str | None = None,
    effort: str | None = None,
    spec_ids: list[int] | None = None,
) -> str:
    """Proposes a new bot as a draft card; the user confirms before it is created."""
    args = {"name": name, "description": description, "harness": harness, "model": model}
    args |= {"effort": effort, "spec_ids": spec_ids or []}
    return await _forward("draft_bot", args)


@server.tool()
async def draft_spec(title: str, category: str, content: str, spec_id: int | None = None) -> str:
    """Proposes a new spec, or an update when ``spec_id`` is given, as a draft card."""
    args = {"title": title, "category": category, "content": content, "spec_id": spec_id}
    return await _forward("draft_spec", args)


@server.tool()
async def list_specs() -> str:
    """Lists specs you can see, with ids, titles and categories."""
    return await _forward("list_specs", {})


if __name__ == "__main__":
    server.run()
