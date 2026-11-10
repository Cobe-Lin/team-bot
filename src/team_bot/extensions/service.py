"""Extension access rules, preset seeding, copying and runtime wiring."""

import hashlib
import json
import os
import shutil
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.extensions import compat, store
from team_bot.harness.base import McpServerSpec
from team_bot.models import Bot, Extension, User
from team_bot.presets import preset_plugins

PRESET_CATEGORY = "开发工具"


def can_read_extension(ext: Extension, user: User) -> bool:
    """Whether ``user`` may view (and therefore mount) ``ext``."""
    return ext.visibility == "public" or ext.owner_id == user.id


def can_edit_extension(ext: Extension, user: User) -> bool:
    """Owners edit their extensions; admins also edit built-in presets."""
    return ext.owner_id == user.id or (ext.is_preset and user.is_admin)


def refresh_components(home: Path, ext: Extension) -> None:
    """Re-reads what the installed extension contains (see :mod:`compat`)."""
    ext.components = compat.components(store.extension_dir(home, ext.id), ext.kind)


def seed_extension_presets(session: Session, home: Path) -> None:
    """Installs bundled plugins (e.g. skill-creator) that are missing.

    Files of existing presets are refreshed from the package on every start so
    upgrades ship new versions; metadata edits by admins are kept. Extensions
    installed before components were recorded are scanned here too.
    """
    existing = {
        e.preset_key: e
        for e in session.scalars(select(Extension).where(Extension.preset_key.is_not(None)))
    }
    for key, path in preset_plugins().items():
        manifest = store.read_manifest(path)
        ext = existing.get(key)
        if ext is None:
            ext = Extension(
                preset_key=key,
                kind=manifest.kind,
                name=manifest.name,
                title=manifest.name,
                description=manifest.description,
                category=PRESET_CATEGORY,
                visibility="public",
                source="preset",
            )
            session.add(ext)
            session.flush()
        store.install(path, home, ext.id)
        refresh_components(home, ext)
    for ext in session.scalars(select(Extension).where(Extension.components.is_(None))):
        refresh_components(home, ext)
    session.commit()


def preset_dir(home: Path, session: Session, key: str) -> Path | None:
    """Installed directory of preset ``key``, if seeded."""
    ext = session.scalar(select(Extension).where(Extension.preset_key == key))
    return store.extension_dir(home, ext.id) if ext else None


def copy_extension(session: Session, home: Path, ext: Extension, user: User) -> Extension:
    """Creates a private copy of ``ext`` (metadata and files) owned by ``user``."""
    copy = Extension(
        owner_id=user.id,
        kind=ext.kind,
        name=ext.name,
        title=ext.title,
        description=ext.description,
        category=ext.category,
        visibility="private",
        source=ext.source if ext.source != "preset" else "upload",
        source_url=ext.source_url,
        forked_from_id=ext.id,
    )
    session.add(copy)
    session.flush()
    store.install(store.extension_dir(home, ext.id), home, copy.id)
    copy.components = ext.components
    return copy


def usable_ids_for(session: Session, home: Path, ids: list[int], user: User) -> list[int]:
    """Returns extension ids ``user`` can mount, copying ones they cannot read."""
    out = []
    for eid in ids:
        ext = session.get(Extension, eid)
        if ext is None:
            continue
        if can_read_extension(ext, user):
            out.append(ext.id)
        else:
            out.append(copy_extension(session, home, ext, user).id)
    return out


def mounted(session: Session, bot: Bot) -> list[Extension]:
    """The bot's mounted extensions, in order."""
    return [e for e in (session.get(Extension, i) for i in bot.extension_ids) if e]


def _skills_plugin(home: Path, skills: list[Extension]) -> Path:
    """Builds (once per content version) a plugin dir that bundles ``skills``.

    Claude Code only loads skills from plugins or settings folders, so mounted
    skills are exposed as one synthetic plugin whose ``skills/<name>`` entries
    are symlinks to the extensions' folders.
    """
    key = json.dumps([(s.id, s.name, s.updated_at.isoformat()) for s in skills])
    digest = hashlib.sha256(key.encode()).hexdigest()[:16]
    root = home / "runtime" / "bot-skills" / digest
    if root.is_dir():
        return root
    tmp = root.with_name(f"{digest}.{os.getpid()}.{store.unique_tmp_name()}")
    (tmp / ".claude-plugin").mkdir(parents=True)
    manifest = {"name": "team-bot-skills", "description": "Skills mounted on this bot"}
    (tmp / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest), "utf-8")
    (tmp / "skills").mkdir()
    used: set[str] = set()
    for skill in skills:
        name = skill.name
        n = 2
        while name in used:
            name, n = f"{skill.name}-{n}", n + 1
        used.add(name)
        target = store.extension_dir(home, skill.id).resolve()
        (tmp / "skills" / name).symlink_to(target, target_is_directory=True)
    try:
        tmp.rename(root)
    except OSError:  # another turn built it concurrently
        shutil.rmtree(tmp, ignore_errors=True)
    return root


def plugin_dirs(home: Path, exts: list[Extension]) -> list[str]:
    """Plugin directories to load for a Claude Code turn."""
    dirs = [str(store.extension_dir(home, e.id)) for e in exts if e.kind == "plugin"]
    skills = [e for e in exts if e.kind == "skill"]
    if skills:
        dirs.append(str(_skills_plugin(home, skills)))
    return dirs


def plugin_mcp(home: Path, exts: list[Extension], env: dict[str, str]) -> list[McpServerSpec]:
    """Local MCP servers of mounted plugins, for harnesses that cannot load plugins."""
    specs: list[McpServerSpec] = []
    for ext in exts:
        if ext.kind == "plugin":
            specs += compat.plugin_mcp_specs(store.extension_dir(home, ext.id), env)
    return specs


def skills_prompt(home: Path, exts: list[Extension]) -> str:
    """A system-prompt section listing skills for harnesses without plugins.

    For plugins, their bundled skills and slash commands are listed; other
    parts (sub-agents, hooks, LSP) need a harness that loads plugins.
    """
    lines = []
    commands = []
    for ext in exts:
        root = store.extension_dir(home, ext.id)
        if ext.kind == "skill":
            lines.append(f"- {ext.name}：{ext.description}（{root / 'SKILL.md'}）")
        else:
            for skill_md in sorted((root / "skills").glob("*/SKILL.md")):
                try:
                    manifest = store.read_manifest(skill_md.parent)
                except store.ExtensionError:
                    continue
                lines.append(f"- {manifest.name}：{manifest.description}（{skill_md}）")
            for name, desc, path in compat.plugin_commands(root):
                commands.append(f"- /{name}{'：' + desc if desc else ''}（{path}）")
    parts = []
    if lines:
        parts.append(
            "## 可用 Skills\n任务与下列 Skill 的描述相符时，"
            "先读取对应的 SKILL.md 并按其中的说明执行"
            "（相对路径以 SKILL.md 所在目录为准）：\n" + "\n".join(lines)
        )
    if commands:
        parts.append(
            "## 可用命令\n用户输入下列斜杠命令，或任务与命令描述相符时，"
            "读取对应的文件并按其中的说明执行"
            "（$ARGUMENTS 换成用户在命令后写的内容）：\n" + "\n".join(commands)
        )
    return "\n\n".join(parts)
