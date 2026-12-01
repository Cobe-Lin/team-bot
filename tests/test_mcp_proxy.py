"""The stdio MCP proxy that bots launch, run as a real subprocess."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class _Stub(BaseHTTPRequestHandler):
    """Answers ``/api/internal/mcp/{tool}`` like the team-bot server."""

    calls: list[tuple[str, str, dict]] = []

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
        """Echoes ``list_extensions``, answers ``list_schedules`` like a foreign server, refuses the rest."""
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        tool = self.path.rsplit("/", 1)[-1]
        _Stub.calls.append((tool, self.headers["Authorization"], body))
        if tool == "list_extensions":
            raw = json.dumps({"text": "#3 lark-im"}).encode()
        elif tool == "list_schedules":
            raw = b"<html>not team-bot</html>"
        else:
            raw = json.dumps({"error": "操作未获批准"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_args):
        """Keeps test output quiet."""


async def test_proxy_lists_tools_and_forwards_calls():
    """Guards against MCP SDK upgrades breaking every bot tool at import time."""
    httpd = HTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "team_bot.mcp_proxy"],
        env={"TEAM_BOT_URL": f"http://127.0.0.1:{httpd.server_port}", "TEAM_BOT_RUN_TOKEN": "tok"},
    )
    try:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            assert {
                "draft_bot",
                "update_bot",
                "list_extensions",
                "search_skills",
                "preview_extension",
                "install_extension",
                "create_extension",
                "get_secret",
                "create_schedule",
                "send_file",
                "read_chat_history",
                "search_chat",
                "read_message",
            } <= names
            ok = await session.call_tool("list_extensions", {})
            assert not ok.is_error and ok.content[0].text == "#3 lark-im"
            denied = await session.call_tool("get_secret", {"name": "X"})
            assert denied.is_error and "操作未获批准" in denied.content[0].text
            wrong = await session.call_tool("list_schedules", {})
            assert wrong.is_error and "不是 team-bot 响应" in wrong.content[0].text
    finally:
        httpd.shutdown()
    assert _Stub.calls[0] == ("list_extensions", "Bearer tok", {})
    assert _Stub.calls[1][0] == "get_secret"


async def test_proxy_ignores_http_proxy_env_for_loopback():
    """Loopback MCP calls must bypass HTTP_PROXY so system proxies cannot return 503."""
    httpd = HTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "team_bot.mcp_proxy"],
        env={
            "TEAM_BOT_URL": f"http://127.0.0.1:{httpd.server_port}",
            "TEAM_BOT_RUN_TOKEN": "tok",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "http_proxy": "http://127.0.0.1:1",
        },
    )
    try:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            ok = await session.call_tool("list_extensions", {})
            assert not ok.is_error and ok.content[0].text == "#3 lark-im"
    finally:
        httpd.shutdown()
