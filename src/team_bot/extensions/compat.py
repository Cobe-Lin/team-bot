"""What a skill or plugin contains, and which harnesses can use it.

Skills are plain folders with a ``SKILL.md``, so every harness can use them
(Claude Code and CodeBuddy load them natively, the rest get a listing in the
system prompt). Plugins follow the Claude Code layout. Claude Code and
CodeBuddy load them as a whole through ``--plugin-dir``; other harnesses only
get the parts team-bot can translate: bundled skills and slash commands (listed
in the prompt) and local ``stdio`` MCP servers (passed to the agent). A plugin
with none of those, e.g. only sub-agents, LSP servers or remote MCP servers,
works only on the native harnesses.
"""

import json
import re
from pathlib import Path

from team_bot.harness.base import McpServerSpec

NATIVE_PLUGIN_HARNESSES = ("claude", "codebuddy")
"""Harnesses that load Claude Code plugins themselves."""

COMPONENT_KEYS = ("skills", "commands", "agents", "mcp_stdio", "mcp_remote", "lsp", "hooks")
_MAX_JSON = 256 * 1024
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _json(path: Path) -> dict:
    """A small JSON object file, or ``{}`` when missing or invalid."""
    try:
        if not path.is_file() or path.stat().st_size > _MAX_JSON:
            return {}
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _inside(root: Path, rel: object) -> Path | None:
    """``root / rel`` when ``rel`` is a relative path that stays inside ``root``."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    path = (root / rel).resolve()
    return path if path.is_relative_to(root.resolve()) else None


def _paths(root: Path, manifest: dict, key: str, default: str) -> list[Path]:
    """The default component folder plus custom paths from ``plugin.json``."""
    extra = manifest.get(key)
    extra = [extra] if isinstance(extra, str) else extra if isinstance(extra, list) else []
    out = [root / default]
    out += [p for p in (_inside(root, e) for e in extra) if p is not None]
    return out


def _count(paths: list[Path], pattern: str) -> int:
    found: set[Path] = set()
    for base in paths:
        if base.is_file() and base.match(pattern.rsplit("/", 1)[-1]):
            found.add(base)
        elif base.is_dir():
            found.update(base.glob(pattern))
    return len(found)


def mcp_servers(root: Path) -> dict[str, dict]:
    """MCP server definitions of a plugin (``.mcp.json`` and ``plugin.json``)."""
    manifest = _json(root / ".claude-plugin" / "plugin.json")
    servers: dict[str, dict] = {}
    sources: list[object] = [_json(root / ".mcp.json")]
    inline = manifest.get("mcpServers")
    if isinstance(inline, str):
        path = _inside(root, inline)
        sources.append(_json(path) if path else {})
    elif isinstance(inline, dict):
        sources.append(inline)
    for data in sources:
        if not isinstance(data, dict):
            continue
        data = data.get("mcpServers", data)
        if isinstance(data, dict):
            servers.update({k: v for k, v in data.items() if isinstance(v, dict)})
    return servers


def components(root: Path, kind: str) -> dict[str, int]:
    """Counts the parts of an installed extension.

    Args:
        root: The extension folder.
        kind: ``skill`` or ``plugin``.
    """
    if kind == "skill":
        return {"skills": 1}
    manifest = _json(root / ".claude-plugin" / "plugin.json")
    servers = mcp_servers(root).values()
    stdio = sum(1 for s in servers if s.get("command") and not s.get("url"))
    lsp = _json(root / ".lsp.json")
    lsp_inline = manifest.get("lspServers")
    counts = {
        "skills": _count(_paths(root, manifest, "skills", "skills"), "*/SKILL.md"),
        "commands": _count(_paths(root, manifest, "commands", "commands"), "*.md"),
        "agents": _count(_paths(root, manifest, "agents", "agents"), "*.md"),
        "mcp_stdio": stdio,
        "mcp_remote": len(servers) - stdio,
        "lsp": len(lsp) + (len(lsp_inline) if isinstance(lsp_inline, dict) else 0),
        "hooks": int((root / "hooks" / "hooks.json").is_file() or "hooks" in manifest),
    }
    return {k: v for k, v in counts.items() if v}


def portable(kind: str, parts: dict | None) -> bool:
    """Whether harnesses without plugin support can still use the extension."""
    if kind == "skill":
        return True
    parts = parts or {}
    return any(parts.get(k) for k in ("skills", "commands", "mcp_stdio"))


def supported_harnesses(kind: str, parts: dict | None) -> list[str] | None:
    """Harnesses that can mount the extension; ``None`` means all of them."""
    return None if portable(kind, parts) else list(NATIVE_PLUGIN_HARNESSES)


def compatible(kind: str, parts: dict | None, harness: str) -> bool:
    """Whether a bot on ``harness`` can mount the extension."""
    return harness in NATIVE_PLUGIN_HARNESSES or portable(kind, parts)


def _expand(value: str, root: Path, env: dict[str, str]) -> str:
    """Expands ``${CLAUDE_PLUGIN_ROOT}`` and ``${VAR}`` from the bot's env only."""

    def sub(m: re.Match) -> str:
        name = m.group(1)
        if name == "CLAUDE_PLUGIN_ROOT":
            return str(root)
        return env.get(name, "")

    return _VAR_RE.sub(sub, value)


def plugin_mcp_specs(root: Path, env: dict[str, str]) -> list[McpServerSpec]:
    """The plugin's local stdio MCP servers, for harnesses that cannot load plugins.

    Variables resolve only from the bot's bound env (never the server's own
    environment), plus ``CLAUDE_PLUGIN_ROOT``.
    """
    specs = []
    for name, server in mcp_servers(root).items():
        command = server.get("command")
        if not isinstance(command, str) or server.get("url"):
            continue
        args = server.get("args") if isinstance(server.get("args"), list) else []
        raw_env = server.get("env") if isinstance(server.get("env"), dict) else {}
        specs.append(
            McpServerSpec(
                re.sub(r"[^A-Za-z0-9_-]", "_", name)[:48] or "plugin",
                _expand(command, root, env),
                [_expand(str(a), root, env) for a in args],
                env={str(k): _expand(str(v), root, env) for k, v in raw_env.items()},
            )
        )
    return specs


def plugin_commands(root: Path) -> list[tuple[str, str, Path]]:
    """``(name, description, path)`` for each slash command of a plugin."""
    from team_bot.extensions.store import ExtensionError, parse_frontmatter

    manifest = _json(root / ".claude-plugin" / "plugin.json")
    out = []
    for base in _paths(root, manifest, "commands", "commands"):
        files = [base] if base.is_file() else sorted(base.glob("*.md")) if base.is_dir() else []
        for path in files:
            try:
                meta, _ = parse_frontmatter(path.read_text("utf-8"))
            except (OSError, UnicodeDecodeError, ExtensionError):
                meta = {}
            desc = str(meta.get("description") or "").strip().replace("\n", " ")[:200]
            out.append((path.stem, desc, path))
    return out
