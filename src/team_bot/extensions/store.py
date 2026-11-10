"""On-disk storage, validation and import of skills and plugins.

A skill is a folder with ``SKILL.md`` (YAML frontmatter with ``name`` and
``description``). A plugin is a Claude Code plugin folder with
``.claude-plugin/plugin.json``. Plugin hooks are stripped on import because
they would run arbitrary commands outside team-bot's approval gate.
"""

import base64
import hashlib
import io
import json
import re
import shutil
import tarfile
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

import httpx
import yaml

MAX_ARCHIVE = 20 * 1024 * 1024
"""Largest uploaded zip."""
MAX_DOWNLOAD = 512 * 1024 * 1024
"""Largest repository or package tarball downloaded (kept on disk, not in memory)."""
DOWNLOAD_TTL = 15 * 60
"""Seconds a downloaded tarball is reused, so a preview and its import share one download."""
NPM_REGISTRY = "https://registry.npmjs.org"
MAX_TOTAL = 50 * 1024 * 1024
MAX_FILES = 500
MAX_TEXT_EDIT = 1024 * 1024
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_SKIP = {".git", "__MACOSX", ".DS_Store", "__pycache__"}


class ExtensionError(ValueError):
    """Invalid or unsafe extension content; ``str(exc)`` is the API detail code."""


@dataclass
class Manifest:
    """Metadata read from a skill or plugin folder."""

    kind: str
    name: str
    description: str


def extensions_root(home: Path) -> Path:
    """Directory holding every extension's files."""
    return home / "extensions"


def extension_dir(home: Path, ext_id: int) -> Path:
    """Directory holding one extension's files."""
    return extensions_root(home) / str(ext_id)


def slugify(text: str) -> str:
    """Turns ``text`` into a lowercase hyphenated name, or ``""``."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:64].strip("-")


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Splits a ``---``-delimited YAML header from a Markdown body.

    Raises:
        ExtensionError: ``invalid_frontmatter`` when the header is missing or bad.
    """
    if not text.startswith("---"):
        raise ExtensionError("invalid_frontmatter")
    parts = text.split("\n---", 1)
    if len(parts) != 2:
        raise ExtensionError("invalid_frontmatter")
    try:
        meta = yaml.safe_load(parts[0].removeprefix("---")) or {}
    except yaml.YAMLError as exc:
        raise ExtensionError("invalid_frontmatter") from exc
    if not isinstance(meta, dict):
        raise ExtensionError("invalid_frontmatter")
    return meta, parts[1].lstrip("-").lstrip("\n")


def read_manifest(root: Path) -> Manifest:
    """Detects the kind of the folder ``root`` and reads its metadata.

    Raises:
        ExtensionError: When neither a plugin manifest nor a valid SKILL.md exists.
    """
    plugin_json = root / ".claude-plugin" / "plugin.json"
    if plugin_json.is_file():
        try:
            data = json.loads(plugin_json.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ExtensionError("invalid_plugin_json") from exc
        name = slugify(str(data.get("name") or "")) if isinstance(data, dict) else ""
        if not name:
            raise ExtensionError("invalid_plugin_json")
        return Manifest("plugin", name, str(data.get("description") or "")[:1024])
    skill_md = root / "SKILL.md"
    if not skill_md.is_file():
        raise ExtensionError("no_skill_or_plugin")
    try:
        meta, _ = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise ExtensionError("invalid_frontmatter") from exc
    name = slugify(str(meta.get("name") or ""))
    description = str(meta.get("description") or "").strip()
    if not name or not description:
        raise ExtensionError("skill_missing_name_or_description")
    return Manifest("skill", name, description[:1024])


def sanitize(root: Path) -> list[str]:
    """Removes plugin hooks and other unsafe entries; returns notes for the user."""
    notes = []
    plugin_json = root / ".claude-plugin" / "plugin.json"
    if (root / "hooks").exists():
        shutil.rmtree(root / "hooks", ignore_errors=True)
        notes.append("hooks_removed")
    if plugin_json.is_file():
        data = json.loads(plugin_json.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "hooks" in data:
            data.pop("hooks")
            plugin_json.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
            if "hooks_removed" not in notes:
                notes.append("hooks_removed")
        if (root / ".mcp.json").is_file() or (isinstance(data, dict) and data.get("mcpServers")):
            notes.append("has_mcp")
    return notes


def _safe_rel(name: str) -> PurePosixPath | None:
    """Validates an archive member path; ``None`` for entries to skip."""
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise ExtensionError("unsafe_path")
    if not path.parts or any(p in _SKIP for p in path.parts):
        return None
    return path


def _unwrap(root: Path) -> Path:
    """Descends into a single top-level folder until a manifest is found."""
    while True:
        if (root / "SKILL.md").is_file() or (root / ".claude-plugin").is_dir():
            return root
        children = [c for c in root.iterdir() if c.name not in _SKIP]
        if len(children) != 1 or not children[0].is_dir():
            return root
        root = children[0]


def extract_zip(data: bytes, dest: Path) -> Path:
    """Safely extracts a zip archive into ``dest``; returns the content root.

    Raises:
        ExtensionError: On oversized, malformed or unsafe archives.
    """
    if len(data) > MAX_ARCHIVE:
        raise ExtensionError("archive_too_large")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExtensionError("invalid_archive") from exc
    total = count = 0
    with archive:
        for info in archive.infolist():
            # Symlinks are stored with the S_IFLNK bit in the external attributes.
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ExtensionError("unsafe_path")
            rel = _safe_rel(info.filename)
            if rel is None or info.is_dir():
                continue
            count += 1
            total += info.file_size
            if count > MAX_FILES or total > MAX_TOTAL:
                raise ExtensionError("archive_too_large")
            target = dest.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)
    return _unwrap(dest)


Tarball = bytes | Path
"""A gzipped tarball, in memory or as a downloaded file."""


def open_tarball(data: Tarball) -> tarfile.TarFile:
    """Opens a gzipped tarball held in memory or on disk.

    Raises:
        ExtensionError: ``invalid_archive`` when it is not one.
    """
    try:
        if isinstance(data, Path):
            return tarfile.open(name=data, mode="r:gz")
        return tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except (tarfile.TarError, OSError) as exc:
        raise ExtensionError("invalid_archive") from exc


def extract_tar_subdir(data: Tarball, subpath: str, dest: Path) -> Path:
    """Extracts ``subpath`` of a tarball with one top-level dir into ``dest``.

    Only the chosen folder counts toward the file and size limits, so a
    small skill inside a big repository is fine.

    Raises:
        ExtensionError: On unsafe members, size limits or a missing sub-path.
    """
    prefix = PurePosixPath(subpath.strip("/")) if subpath.strip("/") else None
    total = count = 0
    with open_tarball(data) as archive:
        for member in archive:
            rel = _safe_rel(member.name)
            if rel is None or len(rel.parts) < 2:
                continue
            rel = PurePosixPath(*rel.parts[1:])  # drop "<repo>-<sha>/"
            if prefix is not None:
                if rel.parts[: len(prefix.parts)] != prefix.parts:
                    continue
                rel = PurePosixPath(*rel.parts[len(prefix.parts) :])
                if not rel.parts:
                    continue
            if member.isdir():
                continue
            if not member.isfile():
                raise ExtensionError("unsafe_path")
            count += 1
            total += member.size
            if count > MAX_FILES or total > MAX_TOTAL:
                raise ExtensionError("archive_too_large")
            target = dest.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            src = archive.extractfile(member)
            if src is not None:
                with src, target.open("wb") as out:
                    shutil.copyfileobj(src, out)
    if count == 0:
        raise ExtensionError("github_path_not_found")
    return _unwrap(dest)


_GITHUB_RE = re.compile(
    r"^https?://github\.com/(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)(?:\.git)?"
    r"(?:/(?:tree|blob)/(?P<ref>[^/]+)(?:/(?P<path>.*))?)?/?$"
)


def parse_github_url(url: str) -> tuple[str, str, str, str]:
    """Returns ``(owner, repo, ref, path)`` from a GitHub repo or tree URL.

    Raises:
        ExtensionError: ``invalid_github_url`` for anything else.
    """
    m = _GITHUB_RE.match(url.strip())
    if not m:
        raise ExtensionError("invalid_github_url")
    path = (m["path"] or "").removesuffix("SKILL.md").strip("/")
    return m["owner"], m["repo"], m["ref"] or "HEAD", path


def _cached(cache_dir: Path, key: str) -> Path:
    """The cache file for ``key``; drops files older than ``DOWNLOAD_TTL``."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for old in cache_dir.iterdir():
        try:
            if now - old.stat().st_mtime > DOWNLOAD_TTL:
                old.unlink()
        except OSError:
            pass
    return cache_dir / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".tgz")


async def _download(
    client: httpx.AsyncClient, url: str, target: Path, error: str, check=None
) -> Path:
    """Streams ``url`` into a ``.part`` file next to ``target``.

    The caller renames it to ``target`` once it is verified.

    Args:
        client: HTTP client to use.
        url: What to download.
        target: Final file name; the ``.part`` file sits beside it.
        error: Detail code raised when the request fails.
        check: Optional ``hashlib`` object fed every chunk.

    Raises:
        ExtensionError: ``error`` on a failed request, ``archive_too_large``.
    """
    part = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.part")
    size = 0
    try:
        async with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                raise ExtensionError(error)
            with part.open("wb") as out:
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_DOWNLOAD:
                        raise ExtensionError("archive_too_large")
                    if check is not None:
                        check.update(chunk)
                    out.write(chunk)
    except httpx.HTTPError as exc:
        part.unlink(missing_ok=True)
        raise ExtensionError(error) from exc
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return part


async def fetch_github_tarball(owner: str, repo: str, ref: str, *, cache_dir: Path) -> Path:
    """Downloads a repository tarball from codeload to disk.

    The file is reused for ``DOWNLOAD_TTL`` seconds, so previewing and then
    importing a big repository downloads it once.

    Raises:
        ExtensionError: ``github_fetch_failed`` or ``archive_too_large``.
    """
    target = _cached(cache_dir, f"github:{owner}/{repo}@{ref}")
    if target.is_file():
        return target
    url = f"https://codeload.github.com/{owner}/{repo}/tar.gz/{ref}"
    timeout = httpx.Timeout(30, read=60)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        part = await _download(client, url, target, "github_fetch_failed")
    part.replace(target)
    return target


def npm_package_url(name: str, version: str | None = None) -> str:
    """The npmjs.com page of a package, at ``version`` when given."""
    base = f"https://www.npmjs.com/package/{name}"
    return f"{base}/v/{version}" if version else base


async def fetch_npm_package(name: str, spec: str, *, cache_dir: Path) -> tuple[Path, str]:
    """Downloads a package tarball from the public npm registry to disk.

    Nothing is installed or run: the registry's ``.tgz`` is only read later.
    ``spec`` is an exact version or a dist-tag such as ``latest``. The
    download is checked against the registry's integrity hash.

    Returns:
        ``(tarball path, resolved version)``.

    Raises:
        ExtensionError: ``npm_package_not_found``, ``npm_fetch_failed`` or
            ``archive_too_large``.
    """
    timeout = httpx.Timeout(30, read=60)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        try:
            resp = await client.get(
                f"{NPM_REGISTRY}/{quote(name, safe='@')}",
                headers={"Accept": "application/vnd.npm.install-v1+json"},
            )
        except httpx.HTTPError as exc:
            raise ExtensionError("npm_fetch_failed") from exc
        if resp.status_code == 404:
            raise ExtensionError("npm_package_not_found")
        if resp.status_code != 200:
            raise ExtensionError("npm_fetch_failed")
        try:
            meta = resp.json()
            versions = meta.get("versions") or {}
            version = spec if spec in versions else (meta.get("dist-tags") or {}).get(spec)
            dist = versions[version]["dist"] if version in versions else None
        except (ValueError, AttributeError, KeyError, TypeError) as exc:
            raise ExtensionError("npm_fetch_failed") from exc
        if not dist:
            raise ExtensionError("npm_package_not_found")
        url = str(dist.get("tarball") or "")
        if urlsplit(url).scheme != "https" or urlsplit(url).hostname != "registry.npmjs.org":
            raise ExtensionError("npm_fetch_failed")
        target = _cached(cache_dir, f"npm:{name}@{version}")
        if target.is_file():
            return target, version
        algo, expected = _npm_digest(dist)
        check = hashlib.new(algo) if algo else None
        part = await _download(client, url, target, "npm_fetch_failed", check)
    if check is not None and check.digest() != expected:
        part.unlink(missing_ok=True)
        raise ExtensionError("npm_fetch_failed")
    part.replace(target)
    return target, version


def _npm_digest(dist: dict) -> tuple[str | None, bytes]:
    """The hash algorithm and digest the registry publishes for a tarball."""
    for item in str(dist.get("integrity") or "").split():
        algo, _, b64 = item.partition("-")
        if algo in ("sha512", "sha384", "sha256"):
            try:
                return algo, base64.b64decode(b64)
            except ValueError:
                continue
    if shasum := dist.get("shasum"):
        try:
            return "sha1", bytes.fromhex(str(shasum))
        except ValueError:
            pass
    return None, b""


def staging_dir(home: Path) -> Path:
    """Creates a fresh temporary folder under ``home/tmp``."""
    base = home / "tmp"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="ext-", dir=base))


def install(src: Path, home: Path, ext_id: int) -> None:
    """Moves a validated folder into place as extension ``ext_id``'s files."""
    dest = extension_dir(home, ext_id)
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, symlinks=False)
    _sync_links(home)


def remove(home: Path, ext_id: int) -> None:
    """Deletes extension ``ext_id``'s files."""
    shutil.rmtree(extension_dir(home, ext_id), ignore_errors=True)
    _sync_links(home)


def _sync_links(home: Path) -> None:
    """Refreshes the global skill links after the store changed."""
    from team_bot.extensions import links

    links.sync(home)


def resolve_file(root: Path, rel: str) -> Path:
    """Resolves ``rel`` inside ``root``, rejecting escapes.

    Raises:
        ExtensionError: ``unsafe_path`` when ``rel`` leaves ``root``.
    """
    root = root.resolve()
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise ExtensionError("unsafe_path")
    return target


def file_tree(root: Path) -> list[dict]:
    """Lists files under ``root`` as ``[{path, size}]`` sorted by path."""
    out = []
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink():
            out.append({"path": p.relative_to(root).as_posix(), "size": p.stat().st_size})
    return out


def read_text(path: Path) -> str | None:
    """Returns a file's UTF-8 text, or ``None`` for binary or large files."""
    if path.stat().st_size > MAX_TEXT_EDIT:
        return None
    data = path.read_bytes()
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def zip_folder(root: Path, top: str) -> bytes:
    """Zips ``root`` under a top-level folder named ``top``."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in file_tree(root):
            archive.write(root / item["path"], f"{top}/{item['path']}")
    return buf.getvalue()


def write_skill_md(dest: Path, text: str) -> None:
    """Writes pasted SKILL.md text as a one-file skill in ``dest``."""
    if len(text.encode()) > MAX_TEXT_EDIT:
        raise ExtensionError("file_too_large")
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "SKILL.md").write_text(text, encoding="utf-8")


def unique_tmp_name() -> str:
    """Random folder name for scratch copies."""
    return uuid.uuid4().hex[:12]
