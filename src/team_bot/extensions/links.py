"""Global skill symlinks, so every harness on the server finds installed skills.

Each installed skill is linked by name into the user-level skill folders that
the harnesses scan on their own:

* ``~/.claude/skills``: Claude Code (and CodeBuddy).
* ``~/.agents/skills``: the shared location read by Codex, ZCode, CodeBuddy,
  OpenCode and Gemini CLI.
* ``~/.gemini/config/skills``: Antigravity.

Links are reconciled against the extension store, so creating, updating or
deleting a skill keeps them current. Only symlinks that point into the store
are ever changed or removed; a real folder or a foreign link with the same name
is left alone and that skill is simply not linked there.

``TEAM_BOT_SKILL_LINK_HOME`` overrides the home folder the links go into;
``off`` disables linking.
"""

import logging
import os
from pathlib import Path

from team_bot.extensions import store

log = logging.getLogger(__name__)

LINK_HOME_ENV = "TEAM_BOT_SKILL_LINK_HOME"
SKILL_DIRS = (
    Path(".claude") / "skills",
    Path(".agents") / "skills",
    Path(".gemini") / "config" / "skills",
)


def link_home() -> Path | None:
    """The home folder that gets the links, or ``None`` when linking is off."""
    value = os.environ.get(LINK_HOME_ENV, "").strip()
    if value.lower() in ("off", "0", "false", "no"):
        return None
    return Path(value).expanduser() if value else Path.home()


def wanted(home: Path) -> dict[str, Path]:
    """``{skill name: folder}`` for every installed skill; lowest id wins a name."""
    root = store.extensions_root(home)
    if not root.is_dir():
        return {}
    folders = sorted((p for p in root.iterdir() if p.name.isdigit()), key=lambda p: int(p.name))
    out: dict[str, Path] = {}
    for folder in folders:
        try:
            manifest = store.read_manifest(folder)
        except (store.ExtensionError, OSError):
            continue
        if manifest.kind == "skill" and manifest.name and "/" not in manifest.name:
            out.setdefault(manifest.name, folder.resolve())
    return out


def _ours(link: Path, store_root: Path) -> bool:
    """Whether ``link`` is a symlink team-bot made into the extension store."""
    return link.is_symlink() and Path(os.path.realpath(link)).is_relative_to(store_root)


def sync(home: Path, user_home: Path | None = None) -> None:
    """Makes the global skill links match the installed skills.

    Args:
        home: team-bot's data folder (holding ``extensions``).
        user_home: Folder receiving the links; defaults to :func:`link_home`.
    """
    user_home = user_home or link_home()
    if user_home is None:
        return
    skills = wanted(home)
    store_root = store.extensions_root(home).resolve()
    for rel in SKILL_DIRS:
        target_dir = user_home / rel
        try:
            if target_dir.is_dir():
                for entry in target_dir.iterdir():
                    if _ours(entry, store_root) and (
                        entry.name not in skills
                        or Path(os.path.realpath(entry)) != skills[entry.name]
                    ):
                        entry.unlink()
            if not skills:
                continue
            target_dir.mkdir(parents=True, exist_ok=True)
            for name, folder in skills.items():
                link = target_dir / name
                if link.exists() or link.is_symlink():
                    continue  # already linked, or a skill that is not ours
                link.symlink_to(folder, target_is_directory=True)
        except OSError:
            log.warning("could not sync skill links in %s", target_dir, exc_info=True)
