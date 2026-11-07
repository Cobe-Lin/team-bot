"""On-disk storage, validation and import of skills and plugins.

A skill is a folder with ``SKILL.md`` (YAML frontmatter with ``name`` and
``description``). A plugin is a Claude Code plugin folder with
``.claude-plugin/plugin.json``. Plugin hooks are stripped on import because
they would run arbitrary commands outside team-bot's approval gate.
"""

import io
import json
import re
import shutil
import tarfile
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import httpx
import yaml

MAX_ARCHIVE = 20 * 1024 * 1024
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


def extract_tar_subdir(data: bytes, subpath: str, dest: Path) -> Path:
    """Extracts ``subpath`` of a GitHub tarball (one top-level dir) into ``dest``.

    Raises:
        ExtensionError: On unsafe members, size limits or a missing sub-path.
    """
    prefix = PurePosixPath(subpath.strip("/")) if subpath.strip("/") else None
    total = count = 0
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except tarfile.TarError as exc:
        raise ExtensionError("invalid_archive") from exc
    with archive:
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


async def fetch_github_tarball(owner: str, repo: str, ref: str) -> bytes:
    """Downloads a repository tarball from codeload, capped at ``MAX_ARCHIVE``.

    Raises:
        ExtensionError: ``github_fetch_failed`` or ``archive_too_large``.
    """
    url = f"https://codeload.github.com/{owner}/{repo}/tar.gz/{ref}"
    buf = bytearray()
    try:
        async with (
            httpx.AsyncClient(timeout=30, follow_redirects=True) as client,
            client.stream("GET", url) as resp,
        ):
            if resp.status_code != 200:
                raise ExtensionError("github_fetch_failed")
            async for chunk in resp.aiter_bytes():
                buf.extend(chunk)
                if len(buf) > MAX_ARCHIVE:
                    raise ExtensionError("archive_too_large")
    except httpx.HTTPError as exc:
        raise ExtensionError("github_fetch_failed") from exc
    return bytes(buf)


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


def remove(home: Path, ext_id: int) -> None:
    """Deletes extension ``ext_id``'s files."""
    shutil.rmtree(extension_dir(home, ext_id), ignore_errors=True)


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
