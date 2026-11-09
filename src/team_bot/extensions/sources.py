"""Where a GitHub-hosted skill comes from, in the forms people paste.

Besides GitHub URLs this accepts the install commands of the open skills
ecosystem (``npx skills add owner/repo --skill name`` and friends),
``owner/repo@skill`` shorthands and skills.sh links. They are only parsed:
team-bot never runs ``npx`` or any package code, it downloads the repository
tarball and imports the chosen folder through the normal, previewed path.
"""

import io
import re
import shlex
import tarfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from team_bot.extensions.store import (
    ExtensionError,
    _safe_rel,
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
MAX_SKILL_MD = 256 * 1024
"""Largest SKILL.md read while listing a repository's skills."""


@dataclass
class SkillSource:
    """A parsed reference to a skill or plugin on GitHub.

    Attributes:
        owner: Repository owner.
        repo: Repository name.
        ref: Branch, tag or commit; ``HEAD`` for the default branch.
        path: Folder inside the repository, ``""`` for the root.
        skill: Skill name to look for when ``path`` is not known.
    """

    owner: str
    repo: str
    ref: str = "HEAD"
    path: str = ""
    skill: str | None = None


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


def parse_source(raw: str) -> SkillSource:
    """Parses what a user pasted into a :class:`SkillSource`.

    Accepted forms: a GitHub repo, tree or blob URL; ``owner/repo`` or
    ``owner/repo@skill``; ``https://skills.sh/owner/repo/skill``; and
    ``npx skills add <any of those> [--skill name]`` (also via pnpm dlx,
    bunx, yarn dlx, or the older ``add-skill`` CLI).

    Raises:
        ExtensionError: ``invalid_skill_source`` when nothing matches.
    """
    text = raw.strip()
    skill = None
    args = _install_args(text)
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


def _parse_target(text: str) -> SkillSource:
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
    raise ExtensionError("invalid_skill_source")


def source_url(owner: str, repo: str, ref: str, path: str) -> str:
    """The GitHub web URL of a folder at ``ref``."""
    base = f"https://github.com/{owner}/{repo}"
    if not path and ref == "HEAD":
        return base
    return f"{base}/tree/{ref}/{path}".rstrip("/")


def scan_tarball(data: bytes) -> RepoScan:
    """Lists the skills and plugins in a GitHub tarball without extracting it.

    Raises:
        ExtensionError: ``invalid_archive`` or ``unsafe_path``.
    """
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except tarfile.TarError as exc:
        raise ExtensionError("invalid_archive") from exc
    with archive:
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
