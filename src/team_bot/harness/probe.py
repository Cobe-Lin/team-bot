"""Helpers for detecting installed CLIs."""

import asyncio
import shutil

from team_bot.harness.base import DriverStatus


async def probe_cli(binary: str, *args: str, timeout: float = 10) -> DriverStatus:
    """Checks that ``binary`` is on PATH and reports its version output.

    Args:
        binary: Executable name.
        *args: Arguments printing the version, e.g. ``--version``.
        timeout: Seconds to wait for the version command.

    Returns:
        Availability and the first line of the version output.
    """
    path = shutil.which(binary)
    if path is None:
        return DriverStatus(False, detail=f"`{binary}` not found on PATH")
    try:
        proc = await asyncio.create_subprocess_exec(
            path,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (OSError, TimeoutError) as exc:
        return DriverStatus(False, detail=f"`{binary}` failed to start: {exc}")
    lines = out.decode(errors="replace").strip().splitlines()
    return DriverStatus(proc.returncode == 0, version=lines[0] if lines else None, detail=path)
