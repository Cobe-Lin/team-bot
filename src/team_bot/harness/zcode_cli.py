"""Installs the ZCode CLI on Linux servers from the official desktop package.

ZCode ships its CLI (``zcode.cjs``) only inside the desktop app. The ACP
bridge (``zcode-acp-server``) needs it, so a server without the desktop app
gets it from the official ``.deb`` on cdn-zcode.z.ai: the package is
verified against the sha512 in the release manifest, and only the parts the
CLI uses (``glm``, ``config``, ``tools``) are unpacked. The app layout is
kept, plus ``glm/provider`` pointing at ``config/provider``, where the CLI
looks for its built-in provider config.
"""

import base64
import hashlib
import platform
import re
import shutil
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

import httpx

CDN = "https://cdn-zcode.z.ai/zcode/electron/releases"
DOWNLOAD_PAGE = "https://zcode.z.ai/en"
FALLBACK_VERSION = "3.17.2"
"""Used when the download page cannot be read for the latest version."""

HOME = Path.home() / ".local" / "share" / "zcode"
"""Where the CLI is unpacked; ``cli_path()`` finds it here."""

PARTS = ("glm", "config", "tools")
"""Directories under ``resources/`` the CLI needs."""

RESOURCES = "opt/ZCode/resources/"

BIN = Path.home() / ".local" / "bin"
"""Where the ``zcode`` launcher goes, so ``zcode login`` works in a terminal."""


APP_SHIM = Path.home() / ".local" / "share" / "zcode-app"
"""Where :func:`app_cli` lays out the macOS app's CLI the way it expects."""


def app_cli(cli: Path, dest: Path = APP_SHIM) -> Path:
    """The desktop app's ``zcode.cjs``, laid out so it finds its provider config.

    The CLI looks for ``provider/zcode-builtin.json`` next to its real path.
    ZCode.app 3.18 ships it in ``Resources/config/provider`` instead, so run
    from the app the CLI fails with "无法定位 CLI ZCode Built-in Provider
    Config". This copies ``zcode.cjs`` (a symlink would resolve back into the
    app) into ``dest/glm`` and links everything else back to the app, plus
    ``glm/provider``. The copy is refreshed when the app updates.

    Returns:
        The path to run: ``cli`` itself when it needs no help or the layout
        cannot be built.
    """
    glm = cli.parent
    resources = glm.parent
    provider = resources / "config" / "provider"
    if (glm / "provider" / "zcode-builtin.json").is_file() or not provider.is_dir():
        return cli
    target = dest / "glm" / "zcode.cjs"
    try:
        src = cli.stat()
        if target.is_file():
            have = target.stat()
            if have.st_size == src.st_size and int(have.st_mtime) == int(src.st_mtime):
                return target
        dest.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".zcode-app-", dir=dest.parent))
        try:
            (staging / "glm").mkdir()
            shutil.copy2(cli, staging / "glm" / "zcode.cjs")
            for entry in glm.iterdir():
                if entry.name not in ("zcode.cjs", "provider"):
                    (staging / "glm" / entry.name).symlink_to(entry)
            (staging / "glm" / "provider").symlink_to(provider)
            for part in PARTS:
                if part != "glm" and (resources / part).exists():
                    (staging / part).symlink_to(resources / part)
            old = dest.with_name(dest.name + ".old")
            shutil.rmtree(old, ignore_errors=True)
            if dest.exists():
                dest.rename(old)
            staging.rename(dest)
            shutil.rmtree(old, ignore_errors=True)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    except OSError:
        return cli
    return target


def cli_path(home: Path | None = None) -> Path:
    """The ``zcode.cjs`` an install under ``home`` (default :data:`HOME`) provides."""
    return (home or HOME) / "glm" / "zcode.cjs"


def arch() -> str | None:
    """The package architecture for this machine, or None if unsupported."""
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "x64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    return None


def _version_key(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.split("."))


def latest_version(page: str, arch_name: str) -> str | None:
    """Highest release the download page links for ``arch_name``."""
    found = set(re.findall(rf"releases/(\d+(?:\.\d+)+)/linux-{arch_name}/", page))
    return max(found, key=_version_key) if found else None


def parse_manifest(text: str, filename: str) -> str | None:
    """The base64 sha512 of ``filename`` in an electron-builder ``latest.yml``."""
    m = re.search(
        rf"-\s*url:\s*{re.escape(filename)}\s*\n\s*sha512:\s*(\S+)",
        text,
    )
    return m.group(1) if m else None


def ar_member(path: Path, prefix: str) -> tuple[int, int, str]:
    """Offset, size and name of the first ``ar`` member starting with ``prefix``.

    A ``.deb`` is an ``ar`` archive of ``debian-binary``, ``control.tar.*``
    and ``data.tar.*``.

    Raises:
        ValueError: Not an ``ar`` archive, or no such member.
    """
    with path.open("rb") as f:
        if f.read(8) != b"!<arch>\n":
            raise ValueError("不是有效的 .deb 安装包")
        while header := f.read(60):
            if len(header) < 60:
                break
            name = header[:16].decode().strip().rstrip("/")
            size = int(header[48:58].decode().strip())
            offset = f.tell()
            if name.startswith(prefix):
                return offset, size, name
            f.seek(size + (size % 2), 1)
    raise ValueError(f".deb 里没有 {prefix}")


class _Slice:
    """A read-only window onto part of a file, for ``tarfile``."""

    def __init__(self, f, offset: int, size: int):
        self.f, self.start, self.end = f, offset, offset + size
        f.seek(offset)

    def read(self, n: int = -1) -> bytes:
        left = self.end - self.f.tell()
        return self.f.read(left if n < 0 else min(n, left))


def unpack(deb: Path, dest: Path) -> None:
    """Unpacks the CLI parts of ``deb`` into ``dest`` (replaced atomically).

    Raises:
        ValueError: The package does not hold the expected files.
    """
    offset, size, name = ar_member(deb, "data.tar")
    mode = {"xz": "r|xz", "gz": "r|gz", "bz2": "r|bz2", "tar": "r|"}[name.rsplit(".", 1)[-1]]
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".zcode-", dir=dest.parent))
    try:
        with deb.open("rb") as f, tarfile.open(fileobj=_Slice(f, offset, size), mode=mode) as tar:
            for member in tar:
                rel = member.name.removeprefix("./")
                if not rel.startswith(RESOURCES):
                    continue
                rel = rel[len(RESOURCES) :]
                if not rel or rel.split("/", 1)[0] not in PARTS:
                    continue
                member.name = rel
                # The "data" filter refuses absolute paths, ".." and links
                # pointing outside staging.
                tar.extract(member, staging, filter="data")
        if not cli_path(staging).is_file():
            raise ValueError("安装包里没有找到 zcode.cjs")
        provider = staging / "glm" / "provider"
        if not provider.exists():
            provider.symlink_to(Path("..") / "config" / "provider")
        old = dest.with_name(dest.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            dest.rename(old)
        staging.rename(dest)
        shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def write_launcher(cli: Path, bin_dir: Path = BIN) -> Path | None:
    """Writes a ``zcode`` launcher for ``cli`` unless a ``zcode`` is already there.

    Returns:
        The launcher path, or None when one already existed.
    """
    launcher = bin_dir / "zcode"
    if launcher.exists() or launcher.is_symlink():
        return None
    bin_dir.mkdir(parents=True, exist_ok=True)
    launcher.write_text(f'#!/bin/sh\nexec node "{cli}" "$@"\n')
    launcher.chmod(0o755)
    return launcher


async def install(
    log: Callable[[str], None], home: Path | None = None, bin_dir: Path | None = None
) -> Path:
    """Downloads, verifies and unpacks the latest ZCode CLI into ``home``.

    Args:
        log: Receives progress lines for the install log.
        home: Install directory; :data:`HOME` by default.
        bin_dir: Where the ``zcode`` launcher is written; :data:`BIN` by default.

    Returns:
        Path to the installed ``zcode.cjs``.

    Raises:
        RuntimeError: Unsupported machine, download failure or a bad package.
    """
    home, bin_dir = home or HOME, bin_dir or BIN
    arch_name = arch()
    if arch_name is None:
        raise RuntimeError(f"ZCode 没有 {platform.machine()} 架构的 Linux 版本")
    async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
        version = None
        try:
            page = await client.get(DOWNLOAD_PAGE)
            version = latest_version(page.text, arch_name)
        except httpx.HTTPError:
            pass
        version = version or FALLBACK_VERSION
        base = f"{CDN}/{version}/linux-{arch_name}"
        filename = f"ZCode-{version}-linux-{arch_name}.deb"
        try:
            manifest = await client.get(f"{base}/latest.yml")
            manifest.raise_for_status()
        except httpx.HTTPError as exc:
            raise RuntimeError(f"读取 ZCode {version} 的发布清单失败：{exc}") from exc
        expected = parse_manifest(manifest.text, filename)
        if not expected:
            raise RuntimeError(f"发布清单里没有 {filename}")
        log(f"下载 ZCode {version}（{filename}）")
        home.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=home.parent, suffix=".deb") as tmp:
            digest = hashlib.sha512()
            try:
                async with client.stream("GET", f"{base}/{filename}", timeout=600) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    done, step = 0, 0
                    async for chunk in resp.aiter_bytes(1 << 20):
                        tmp.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        if total and done * 4 // total > step:
                            step = done * 4 // total
                            log(f"已下载 {done * 100 // total}%（{done >> 20} MB）")
            except httpx.HTTPError as exc:
                raise RuntimeError(f"下载 ZCode 失败：{exc}") from exc
            tmp.flush()
            if base64.b64encode(digest.digest()).decode() != expected:
                raise RuntimeError("下载的 ZCode 安装包校验失败（sha512 不一致），已丢弃")
            log("校验通过，解出 CLI")
            try:
                unpack(Path(tmp.name), home)
            except (ValueError, tarfile.TarError, OSError) as exc:
                raise RuntimeError(f"解包 ZCode 失败：{exc}") from exc
    cli = cli_path(home)
    log(f"ZCode CLI 已安装到 {cli}")
    if launcher := write_launcher(cli, bin_dir):
        log(f"已创建 {launcher}，在服务器终端运行 zcode login 登录（不在 PATH 时用完整路径）")
    return cli
