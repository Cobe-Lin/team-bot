"""Per-turn NDJSON event logs under ``home/logs/runs``."""

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from team_bot.harness.base import Event


class RunLog:
    """Appends driver events for one turn to an NDJSON file.

    Args:
        home: team-bot home directory.
        run_id: Unique id for the turn.
    """

    def __init__(self, home: Path, run_id: str) -> None:
        """Opens ``home/logs/runs/YYYY-MM-DD/<run_id>.ndjson`` for append."""
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        self.path = home / "logs" / "runs" / day / f"{run_id}.ndjson"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, kind: str, **data: object) -> None:
        """Appends one record."""
        rec = {"ts": datetime.now(UTC).isoformat(), "kind": kind, **data}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    def event(self, event: Event) -> None:
        """Appends a driver event."""
        self.write(type(event).__name__, **asdict(event))
