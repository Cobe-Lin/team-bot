"""Where a skill comes from (GitHub or npm), in the forms people paste.

Besides GitHub URLs this accepts the install commands of the open skills
ecosystem (``npx skills add owner/repo --skill name`` and friends),
``owner/repo@skill`` shorthands and skills.sh links, plus npm packages
(``npm:pkg@1.2.0``, ``@scope/pkg``, an npmjs.com link, ``npx pkg`` or
``npm i pkg``). They are only parsed: team-bot never runs ``npx``, ``npm`` or
any package code, it downloads the repository or package tarball and imports
the chosen folder through the normal, previewed path.
"""

import re
import shlex
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from urllib.parse import unquote

from team_bot.extensions.store import (
    ExtensionError,
    Tarball,
    _safe_rel,
    npm_package_url,
    open_tarball,
    parse_frontmatter,
    parse_github_url,
    slugify,
)

_PART = r"[A-Za-z0-9_.-]+"
_SHORT_RE = re.compile(
    rf"^(?P<owner>{_PART})/(?P<repo>{_PART}?)(?:\.git)?(?:@(?P<skill>{_PART}))?$"
)
_SKILLS_SH_RE = re.compile(
    rf"^https?://(?:www\.)?skills\.sh/(?P<owner>{_PART})/(?P<repo>{_PART})"
    rf"(?:/(?P<skill>{_PART}))?/?$"
)
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_RUNNERS = {"npx", "pnpx", "bunx", "pnpm", "yarn", "bun", "npm", "dlx", "exec", "x", "-y", "--yes"}
_PKG_TOOLS = {"npx", "pnpx", "bunx", "npm", "pnpm", "yarn", "bun"}
_PKG_VERBS = {"dlx", "exec", "x", "i", "install", "add"}
_NPM_NAME = r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*"
_NPM_SPEC_RE = re.compile(
    rf"^(?P<name>{_NPM_NAME})(?:@(?P<version>[A-Za-z0-9._+-]+))?(?:#(?P<path>[^#]*))?$",
    re.IGNORECASE,
)
_NPMJS_RE = re.compile(
    rf"^https?://(?:www\.)?npmjs\.(?:com|org)/package/(?P<name>{_NPM_NAME})"
    r"(?:/v/(?P<version>[A-Za-z0-9._+-]+))?/?(?:[?#].*)?$",
    re.IGNORECASE,
)
MAX_SKILL_MD = 256 * 1024
"""Largest SKILL.md read while listing a repository's skills."""


@dataclass
class SkillSource:
    """A parsed reference to a skill or plugin on GitHub or npm.

    Attributes:
        owner: Repository owner (GitHub only).
        repo: Repository name (GitHub only).
        ref: Branch, tag or commit; ``HEAD`` for the default branch. For npm,
            an exact version or a dist-tag, ``latest`` by default.
        path: Folder inside the repository or package, ``""`` for the root.
        skill: Skill name to look for when ``path`` is not known.
        npm: Package name when the source is an npm package.
    """

    owner: str
    repo: str
    ref: str = "HEAD"
    path: str = ""
    skill: str | None = None
    npm: str | None = None

    def pinned(self, at: str | None, folder: str) -> str:
        """A source string that re-imports ``folder`` exactly.

        Args:
            at: The commit (GitHub) or version (npm) that was read, if known.
            folder: The chosen folder.
        """
        if self.npm:
            path = f"#{folder}" if folder else ""
            return f"npm:{self.npm}@{at or self.ref}{path}"
        return source_url(self.owner, self.repo, at or self.ref, folder)

    def web_url(self, at: str | None, folder: str) -> str:
        """Where a person can look at the source in a browser."""
        if self.npm:
            return npm_package_url(self.npm, at)
        return source_url(self.owner, self.repo, at or self.ref, folder)


@dataclass
class FoundSkill:
    """A SKILL.md found in a repository tarball."""

    path: str
    name: str
    description: str


@dataclass
class RepoScan:
    """What a repository tarball holds.

    Attributes:
        commit: Commit id recorded by ``git archive``, if present.
        skills: Every skill folder (depth unlimited), sorted by path.
        plugin_dirs: Folders with ``.claude-plugin/plugin.json``.
    """

    commit: str | None
    skills: list[FoundSkill] = field(default_factory=list)
    plugin_dirs: list[str] = field(default_factory=list)


def _install_args(text: str) -> list[str] | None:
    """The arguments after ``skills add`` in an install command, else ``None``."""
    try:
        words = shlex.split(text)
    except ValueError:
        return None
    while words and words[0] in _RUNNERS:
        words = words[1:]
    if not words:
        return None
    cli, rest = words[0].split("@", 1)[0], words[1:]
    if cli == "add-skill":
        return rest
    if cli == "skills" and rest and rest[0] in ("add", "install", "a", "i"):
        return rest[1:]
    return None


def _package_arg(text: str) -> str | None:
    """The package named by ``npx pkg ...`` / ``npm i pkg`` and friends."""
    try:
        words = shlex.split(text)
    except ValueError:
        return None
    if not words or words[0] not in _PKG_TOOLS:
        return None
    for word in words[1:]:
        if word in _PKG_TOOLS or word in _PKG_VERBS:
            continue
        if word.startswith("-"):
            if word.startswith("--package="):
                return word.split("=", 1)[1]
            continue
        return word
    return None


def parse_source(raw: str) -> SkillSource:
    """Parses what a user pasted into a :class:`SkillSource`.

    Accepted forms: a GitHub repo, tree or blob URL; ``owner/repo`` or
    ``owner/repo@skill``; ``https://skills.sh/owner/repo/skill``;
    ``npx skills add <any of those> [--skill name]`` (also via pnpm dlx,
    bunx, yarn dlx, or the older ``add-skill`` CLI); and npm packages:
    ``npm:name[@version][#folder]``, ``@scope/name[@version]``, a bare
    ``name[@version]``, an npmjs.com package link, or a command such as
    ``npx name`` or ``npm i name``.

    Raises:
        ExtensionError: ``invalid_skill_source`` when nothing matches.
    """
    text = raw.strip()
    skill = None
    args = _install_args(text)
    if args is None and (pkg := _package_arg(text)) is not None:
        if pkg.split("@", 1)[0] in ("skills", "add-skill"):
            raise ExtensionError("invalid_skill_source")
        return _parse_npm(pkg) or _invalid()
    if args is not None:
        target = None
        words = iter(args)
        for word in words:
            if word in ("-s", "--skill"):
                skill = next(words, None)
            elif word.startswith("--skill="):
                skill = word.split("=", 1)[1]
            elif word in ("-a", "--agent"):
                next(words, None)
            elif not word.startswith("-") and target is None:
                target = word
        if target is None:
            raise ExtensionError("invalid_skill_source")
        text = target
    source = _parse_target(text)
    if skill:
        if not re.fullmatch(_PART, skill):
            raise ExtensionError("invalid_skill_source")
        source.skill = skill
    return source


def _invalid() -> SkillSource:
    raise ExtensionError("invalid_skill_source")


def _parse_npm(text: str) -> SkillSource | None:
    """An npm source from ``name[@version][#folder]``, or ``None``."""
    m = _NPM_SPEC_RE.match(text)
    if not m:
        return None
    path = (m["path"] or "").strip("/")
    if path:
        try:
            if _safe_rel(path) is None:
                return None
        except ExtensionError:
            return None
    return SkillSource("", "", m["version"] or "latest", path, npm=m["name"].lower())


def _parse_target(text: str) -> SkillSource:
    if text.lower().startswith("npm:"):
        return _parse_npm(text[4:].strip()) or _invalid()
    if m := _NPMJS_RE.match(text):
        return SkillSource("", "", m["version"] or "latest", npm=unquote(m["name"]).lower())
    if m := _SKILLS_SH_RE.match(text):
        return SkillSource(m["owner"], m["repo"], skill=m["skill"])
    if m := _SHORT_RE.match(text):
        return SkillSource(m["owner"], m["repo"], skill=m["skill"])
    if text.startswith(("http://", "https://")) and "github.com/" in text:
        try:
            owner, repo, ref, path = parse_github_url(text)
        except ExtensionError as exc:
            raise ExtensionError("invalid_skill_source") from exc
        return SkillSource(owner, repo, ref, path)
    if "/" not in text or text.startswith("@"):
        if npm := _parse_npm(text):
            return npm
    raise ExtensionError("invalid_skill_source")


def source_url(owner: str, repo: str, ref: str, path: str) -> str:
    """The GitHub web URL of a folder at ``ref``."""
    base = f"https://github.com/{owner}/{repo}"
    if not path and ref == "HEAD":
        return base
    return f"{base}/tree/{ref}/{path}".rstrip("/")


def scan_tarball(data: Tarball) -> RepoScan:
    """Lists the skills and plugins in a repository or package tarball.

    Nothing is extracted; only small ``SKILL.md`` files are read.

    Raises:
        ExtensionError: ``invalid_archive`` or ``unsafe_path``.
    """
    with open_tarball(data) as archive:
        comment = (archive.pax_headers or {}).get("comment", "")
        scan = RepoScan(commit=comment if _COMMIT_RE.match(comment) else None)
        for member in archive:
            rel = _safe_rel(member.name)
            if rel is None or len(rel.parts) < 2 or not member.isfile():
                continue
            rel = PurePosixPath(*rel.parts[1:])
            folder = rel.parent.as_posix() if rel.parent.parts else ""
            if rel.name == "plugin.json" and rel.parent.name == ".claude-plugin":
                parent = rel.parent.parent
                scan.plugin_dirs.append(parent.as_posix() if parent.parts else "")
            elif rel.name == "SKILL.md" and member.size <= MAX_SKILL_MD:
                src = archive.extractfile(member)
                if src is None:
                    continue
                with src:
                    try:
                        meta, _ = parse_frontmatter(src.read().decode("utf-8"))
                    except (ExtensionError, UnicodeDecodeError):
                        continue
                name = slugify(str(meta.get("name") or ""))
                description = str(meta.get("description") or "").strip()
                if name and description:
                    scan.skills.append(FoundSkill(folder, name, description[:1024]))
    scan.skills.sort(key=lambda s: s.path)
    return scan


class ManySkills(ExtensionError):
    """The source names a repository holding several skills and none was chosen.

    Attributes:
        skills: The skills to choose from.
        commit: Commit the repository was read at, if known.
    """

    def __init__(self, skills: list[FoundSkill], commit: str | None):
        """Records the choices; the API detail code is ``github_many_skills``."""
        super().__init__("github_many_skills")
        self.skills = skills
        self.commit = commit


def pick_folder(source: SkillSource, scan: RepoScan) -> str:
    """Decides which folder of the repository to import.

    An explicit path wins. A skill name matches a folder name or a SKILL.md
    ``name``. Without either, the repository root is used when it is itself
    a skill or plugin, else its only skill.

    Raises:
        ExtensionError: ``github_skill_not_found`` for an unknown skill name.
        ManySkills: Several skills and nothing to choose by.
    """
    if source.path:
        return source.path
    if source.skill:
        wanted = slugify(source.skill)
        for skill in scan.skills:
            if PurePosixPath(skill.path).name == source.skill or skill.name == wanted:
                return skill.path
        raise ExtensionError("github_skill_not_found")
    if "" in scan.plugin_dirs or any(s.path == "" for s in scan.skills):
        return ""
    if len(scan.skills) == 1 and not scan.plugin_dirs:
        return scan.skills[0].path
    if len(scan.skills) > 1:
        raise ManySkills(scan.skills, scan.commit)
    return ""
