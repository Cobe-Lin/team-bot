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
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except OSError as exc:
        return DriverStatus(False, detail=f"{path} 无法运行：{exc}", found=True)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        cmd = " ".join([binary, *args])
        return DriverStatus(
            False, detail=f"找到了 {path}，但 `{cmd}` {timeout:g} 秒内没有响应", found=True
        )
    lines = out.decode(errors="replace").strip().splitlines()
    version = lines[0] if lines else None
    if proc.returncode != 0:
        return DriverStatus(
            False, version, f"找到了 {path}，但运行失败（退出码 {proc.returncode}）", found=True
        )
    return DriverStatus(True, version=version, detail=path, found=True)
