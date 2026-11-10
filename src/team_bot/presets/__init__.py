"""Built-in content (system bots, plugins) shipped with the package."""

from importlib import resources
from pathlib import Path


def parse_preset(text: str) -> tuple[dict[str, str], str]:
    """Splits ``key: value`` header lines from the body at the first ``---``."""
    head, _, body = text.partition("\n---\n")
    meta = {}
    for line in head.splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, body.strip() + "\n"


def load_presets(kind: str) -> dict[str, tuple[dict[str, str], str]]:
    """Reads ``team_bot/presets/<kind>/*.md`` into ``{key: (meta, body)}``."""
    out = {}
    for entry in resources.files("team_bot.presets").joinpath(kind).iterdir():
        if entry.name.endswith(".md"):
            out[entry.name.removesuffix(".md")] = parse_preset(entry.read_text(encoding="utf-8"))
    return out


def preset_avatar(kind: str, key: str) -> Path | None:
    """The ``presets/<kind>/<key>.png`` shipped as a default avatar, if any."""
    path = Path(str(resources.files("team_bot.presets").joinpath(kind, f"{key}.png")))
    return path if path.is_file() else None


def preset_plugins() -> dict[str, Path]:
    """Returns ``{name: directory}`` of the plugins under ``presets/plugins``."""
    root = Path(str(resources.files("team_bot.presets").joinpath("plugins")))
    return {p.name: p for p in sorted(root.iterdir()) if (p / ".claude-plugin").is_dir()}
