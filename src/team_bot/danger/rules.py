"""Danger rule catalog and matching.

A rule matches a :class:`~team_bot.harness.base.ToolRequest`. Built-in rules
can be disabled per bot; bots can add extra rules of three kinds:

* ``shell``: regular expression searched in the shell command line.
* ``path``: glob matched against touched file paths.
* ``mcp``: exact MCP tool name (without the ``mcp__server__`` prefix).
"""

import fnmatch
import os
import re
from collections.abc import Callable
from dataclasses import dataclass

from team_bot.harness.base import ToolRequest


@dataclass(frozen=True)
class MatchContext:
    """Facts about the run used by path-based rules.

    Attributes:
        writable_roots: Directories the bot may write to freely.
    """

    writable_roots: tuple[str, ...] = ()


def _shell(pattern: str) -> Callable[[ToolRequest, MatchContext], bool]:
    rx = re.compile(pattern, re.IGNORECASE)
    return lambda req, _ctx: req.kind == "shell" and bool(rx.search(req.command or ""))


def _mcp_tool(*names: str) -> Callable[[ToolRequest, MatchContext], bool]:
    def match(req: ToolRequest, _ctx: MatchContext) -> bool:
        return req.kind == "mcp" and req.tool.rsplit("__", 1)[-1] in names

    return match


def _inside(path: str, roots: tuple[str, ...]) -> bool:
    real = os.path.realpath(path)
    return any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _write_outside(req: ToolRequest, ctx: MatchContext) -> bool:
    if req.kind != "write":
        return False
    roots = tuple(os.path.realpath(r) for r in ctx.writable_roots)
    if not req.paths:
        return False
    return any(not _inside(p, roots) for p in req.paths)


@dataclass(frozen=True)
class Rule:
    """A danger rule.

    Attributes:
        id: Stable identifier, also the bypass category.
        label: Short Chinese label shown on cards.
        description: What the rule catches.
        match: Predicate over a tool request.
    """

    id: str
    label: str
    description: str
    match: Callable[[ToolRequest, MatchContext], bool]


BUILTIN_RULES: list[Rule] = [
    Rule(
        "delete_files",
        "删除文件",
        "rm / rmdir / unlink / git clean / find -delete 等删除操作",
        _shell(r"(^|[;&|\s(])(rm|rmdir|unlink|shred)\s|\bgit\s+clean\b|\bfind\b.*\s-delete\b"),
    ),
    Rule(
        "write_outside_repo",
        "写入 repo 外路径",
        "写入或编辑绑定 repo 之外的文件",
        _write_outside,
    ),
    Rule("git_push", "git push", "推送到远程仓库（含强推）", _shell(r"\bgit\s+push\b")),
    Rule(
        "db_ddl",
        "数据库 DDL / 批量 DML",
        "DROP / ALTER / TRUNCATE / CREATE TABLE、DELETE FROM、UPDATE ... SET",
        _shell(
            r"\b(drop|alter|truncate|create)\s+(table|database|schema|index|view)\b"
            r"|\bdelete\s+from\b|\bupdate\s+\S+\s+set\b"
        ),
    ),
    Rule(
        "remote_exec",
        "远程执行",
        "ssh / scp / rsync 到远程主机、kubectl exec、docker exec",
        _shell(r"(^|[;&|\s(])(ssh|scp|sftp|rsync)\s|\bkubectl\s+exec\b|\bdocker\s+exec\b"),
    ),
    Rule("send_email", "发送邮件", "通过 team-bot 发送邮件", _mcp_tool("send_email")),
    Rule(
        "http_write",
        "对外 HTTP 写请求",
        "curl / wget / httpie 的 POST、PUT、PATCH、DELETE 或带请求体的请求",
        _shell(
            r"\bcurl\b.*(\s-X\s*(post|put|patch|delete)\b|\s--request\s+(post|put|patch|delete)\b"
            r"|\s(-d|--data\S*|-F|--form|-T|--upload-file)\s)"
            r"|\bwget\b.*--(post|method)|\bhttps?\s+(post|put|patch|delete)\b"
        ),
    ),
    Rule(
        "install_deps",
        "安装依赖",
        "pip / uv / npm / pnpm / yarn / brew / apt / cargo 等安装命令",
        _shell(
            r"\b(pip3?|npm|pnpm|yarn|bun|brew|apt|apt-get|yum|dnf|cargo|gem|go)\s+"
            r"(install|add|i|get)\b|\buv\s+(add|pip\s+install|tool\s+install)\b|\bnpx\b"
        ),
    ),
    Rule(
        "read_secret", "读取敏感变量", "通过 get_secret 读取敏感环境变量", _mcp_tool("get_secret")
    ),
]

RULES_BY_ID = {r.id: r for r in BUILTIN_RULES}


def _extra_rule(i: int, spec: dict) -> Rule | None:
    kind, pattern = spec.get("kind"), str(spec.get("pattern", "")).strip()
    label = str(spec.get("label") or pattern)[:60]
    if not pattern:
        return None
    if kind == "shell":
        try:
            match = _shell(pattern)
        except re.error:
            return None
    elif kind == "path":

        def match(req: ToolRequest, _ctx: MatchContext) -> bool:
            return req.kind in ("write", "read") and any(
                fnmatch.fnmatch(p, pattern) for p in req.paths
            )

    elif kind == "mcp":
        match = _mcp_tool(pattern)
    else:
        return None
    return Rule(f"custom_{i}", label, f"{kind}: {pattern}", match)


def effective_rules(config: dict | None) -> list[Rule]:
    """Returns built-in rules minus disabled ones, plus extra rules.

    Args:
        config: A bot's ``danger_config``.
    """
    config = config or {}
    disabled = set(config.get("disabled") or [])
    rules = [r for r in BUILTIN_RULES if r.id not in disabled]
    for i, spec in enumerate(config.get("extra") or []):
        if rule := _extra_rule(i, spec):
            rules.append(rule)
    return rules


def match_rules(req: ToolRequest, rules: list[Rule], ctx: MatchContext) -> list[Rule]:
    """Returns every rule ``req`` triggers."""
    return [r for r in rules if r.match(req, ctx)]


def catalog() -> list[dict]:
    """Returns the built-in rules for display."""
    return [{"id": r.id, "label": r.label, "description": r.description} for r in BUILTIN_RULES]
