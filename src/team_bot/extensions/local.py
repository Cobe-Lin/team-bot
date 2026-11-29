"""Discovery of skills and plugins already installed for local agent frameworks.

Scans the server host's home directory for Claude Code, Codex, opencode,
Cursor, Gemini CLI and Antigravity skill folders (and Claude Code plugins), so
an admin can import them into the market without zipping them by hand.
"""

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from team_bot.extensions import store


@dataclass(frozen=True)
class LocalItem:
    """One skill or plugin found on disk.

    Attributes:
        source: Framework key, e.g. ``claude``.
        kind: ``skill`` or ``plugin``.
        name: Folder-derived identifier, unique within ``source`` and ``kind``.
        description: Description from the manifest.
        path: Folder holding the item.
    """

    source: str
    kind: str
    name: str
    description: str
    path: Path


#: Display names of the supported frameworks, in listing order.
SOURCE_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "opencode": "opencode",
    "cursor": "Cursor",
    "gemini": "Gemini CLI",
    "antigravity": "Antigravity",
}

#: Folders skipped while copying, in addition to ``store._SKIP``.
_COPY_SKIP = {"node_modules", ".venv", "venv"}


def _skill_roots(home: Path) -> dict[str, list[Path]]:
    """Folders whose sub-folders are skills, per framework."""
    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return {
        "claude": [home / ".claude" / "skills"],
        "codex": [codex_home / "skills", home / ".agents" / "skills"],
        "opencode": [
            xdg / "opencode" / "skills",
            xdg / "opencode" / "skill",
            home / ".opencode" / "skills",
        ],
        "cursor": [home / ".cursor" / "skills"],
        "gemini": [home / ".gemini" / "skills"],
        "antigravity": [home / ".gemini" / "config" / "skills"],
    }


def _claude_plugins(home: Path) -> list[Path]:
    """Install folders of Claude Code plugins listed in ``installed_plugins.json``."""
    index = home / ".claude" / "plugins" / "installed_plugins.json"
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    plugins = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(plugins, dict):
        return []
    paths = []
    for installs in plugins.values():
        for entry in installs if isinstance(installs, list) else [installs]:
            path = entry.get("installPath") if isinstance(entry, dict) else None
            if isinstance(path, str) and path:
                paths.append(Path(path).expanduser())
    return paths


def _read(path: Path, source: str) -> LocalItem | None:
    """Reads the manifest at ``path``; ``None`` when it is not a valid item."""
    try:
        manifest = store.read_manifest(path)
    except (store.ExtensionError, OSError):
        return None
    return LocalItem(source, manifest.kind, manifest.name, manifest.description, path)


def scan(home: Path | None = None) -> list[LocalItem]:
    """Lists skills and plugins installed for local agent frameworks.

    Args:
        home: Home directory to scan; defaults to the current user's.

    Returns:
        Items ordered by framework, then name, without duplicates.
    """
    home = home or Path.home()
    found: dict[tuple[str, str, str], LocalItem] = {}
    seen: set[Path] = set()

    def add(item: LocalItem | None) -> None:
        if item is None:
            return
        real = item.path.resolve()
        if real in seen:
            return
        seen.add(real)
        found.setdefault((item.source, item.kind, item.name), item)

    for source, roots in _skill_roots(home).items():
        for root in roots:
            try:
                children = sorted(root.iterdir()) if root.is_dir() else []
            except OSError:
                continue
            for child in children:
                if child.name.startswith((".", "_")) or not (child / "SKILL.md").is_file():
                    continue
                add(_read(child, source))
    for path in _claude_plugins(home):
        if (path / ".claude-plugin" / "plugin.json").is_file():
            add(_read(path, "claude"))
    order = list(SOURCE_LABELS)
    return sorted(found.values(), key=lambda i: (order.index(i.source), i.kind, i.name))


def find(source: str, kind: str, name: str, home: Path | None = None) -> LocalItem:
    """Re-resolves one item by scanning, so callers never pass raw paths.

    Raises:
        store.ExtensionError: ``local_not_found`` when no such item exists.
    """
    for item in scan(home):
        if (item.source, item.kind, item.name) == (source, kind, name):
            return item
    raise store.ExtensionError("local_not_found")


def copy_item(src: Path, dest: Path) -> None:
    """Copies ``src`` into ``dest`` following symlinks, within the store limits.

    Raises:
        store.ExtensionError: ``archive_too_large`` past the file or size limit.
    """
    count = 0
    total = 0
    skip = store._SKIP | _COPY_SKIP
    visited: set[Path] = set()

    def walk(folder: Path, target: Path) -> None:
        nonlocal count, total
        real = folder.resolve()
        if real in visited:
            return
        visited.add(real)
        target.mkdir(parents=True, exist_ok=True)
        for child in sorted(folder.iterdir()):
            if child.name in skip:
                continue
            if child.is_dir():
                walk(child, target / child.name)
            elif child.is_file():
                count += 1
                total += child.stat().st_size
                if count > store.MAX_FILES or total > store.MAX_TOTAL:
                    raise store.ExtensionError("archive_too_large")
                shutil.copyfile(child, target / child.name)

    walk(src, dest)
