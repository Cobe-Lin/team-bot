"""Built-in spec templates shipped under ``team_bot/presets/specs``."""

from importlib import resources

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.models import Spec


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


def apply_spec_preset(spec: Spec, meta: dict[str, str], body: str) -> None:
    """Overwrites ``spec`` with the shipped template content."""
    spec.title = meta["title"]
    spec.category = meta["category"]
    spec.description = meta.get("description", "")
    spec.content = body
    spec.visibility = "public"


def seed_spec_presets(session: Session) -> None:
    """Inserts built-in templates that are missing, keyed by file name.

    Existing rows are left alone so admin edits survive restarts; admins can
    restore the shipped text with the reset endpoint.
    """
    existing = set(session.scalars(select(Spec.preset_key).where(Spec.preset_key.isnot(None))))
    for key, (meta, body) in load_presets("specs").items():
        if key not in existing:
            spec = Spec(preset_key=key)
            apply_spec_preset(spec, meta, body)
            session.add(spec)
    session.commit()
