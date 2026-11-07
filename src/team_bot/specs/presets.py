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


def seed_spec_presets(session: Session) -> None:
    """Inserts or refreshes built-in templates, keyed by file name."""
    presets = session.scalars(select(Spec).where(Spec.preset_key.isnot(None)))
    existing = {s.preset_key: s for s in presets}
    for entry in resources.files("team_bot.presets").joinpath("specs").iterdir():
        if not entry.name.endswith(".md"):
            continue
        key = entry.name.removesuffix(".md")
        meta, body = parse_preset(entry.read_text(encoding="utf-8"))
        spec = existing.get(key) or Spec(preset_key=key)
        spec.title = meta["title"]
        spec.category = meta["category"]
        spec.description = meta.get("description", "")
        spec.content = body
        spec.visibility = "public"
        session.add(spec)
    session.commit()
