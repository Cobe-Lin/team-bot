"""Skill and plugin market API."""

import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from team_bot.auth.deps import AdminUser, CurrentUser, SessionDep
from team_bot.db import utcnow
from team_bot.extensions import compat, local, search, sources, store
from team_bot.extensions.service import (
    can_edit_extension,
    can_read_extension,
    copy_extension,
    refresh_components,
)
from team_bot.models import Extension, User

router = APIRouter(prefix="/api/extensions", tags=["extensions"])

MAX_PREVIEW = 30_000
"""Characters of the manifest shown in an import preview."""

Visibility = Literal["private", "public"]
Kind = Literal["skill", "plugin"]


class ExtensionOut(BaseModel):
    """An extension as seen by the requesting user."""

    id: int
    owner_id: int | None
    owner_name: str | None
    kind: str
    name: str
    title: str
    description: str
    category: str
    visibility: str
    source: str
    source_url: str | None
    is_preset: bool
    can_edit: bool
    forked_from_id: int | None
    created_at: datetime
    updated_at: datetime
    notes: list[str] = Field(default_factory=list)
    components: dict[str, int] = Field(default_factory=dict)
    harnesses: list[str] | None = None
    """Harnesses that can mount it; ``None`` means every harness."""


class FileEntry(BaseModel):
    """A file inside an extension."""

    path: str
    size: int


class ExtensionDetail(ExtensionOut):
    """An extension with its file list."""

    files: list[FileEntry]


class FileContent(BaseModel):
    """A text file's content; ``content`` is ``None`` for binary files."""

    path: str
    content: str | None


class FileIn(BaseModel):
    """New content for a text file."""

    content: str = Field(max_length=store.MAX_TEXT_EDIT)


class ExtensionPatch(BaseModel):
    """Editable metadata; name and description come from the manifest."""

    title: str | None = Field(default=None, min_length=1, max_length=120)
    category: str | None = Field(default=None, min_length=1, max_length=40)
    visibility: Visibility | None = None


class MetaIn(BaseModel):
    """Market metadata chosen when importing."""

    category: str = Field(default="其他", min_length=1, max_length=40)
    visibility: Visibility = "private"


class GithubIn(MetaIn):
    """Import from GitHub or npm.

    ``url`` takes anything :func:`sources.parse_source` accepts: a GitHub
    URL, ``owner/repo@skill``, a skills.sh link, an ``npx skills add``
    command, or an npm package (parsed, never run or installed).
    """

    url: str = Field(min_length=1, max_length=500)


class SourceIn(BaseModel):
    """A GitHub or npm source to preview, in any form :class:`GithubIn` accepts."""

    source: str = Field(min_length=1, max_length=500)


class PreviewFile(BaseModel):
    """A file of a previewed import.

    Attributes:
        script: Looks like code the agent could run (scripts/, bin/ or a
            script extension), so it deserves a look before importing.
    """

    path: str
    size: int
    script: bool


class SkillChoice(BaseModel):
    """One of several skills or plugins in a repository; ``source`` previews it."""

    path: str
    name: str
    description: str
    source: str
    kind: str = "skill"


class PreviewOut(BaseModel):
    """What importing a GitHub or npm source would add, without saving anything.

    When the repository or package holds several skills and none was named,
    only ``choices`` is filled. Otherwise ``source`` is pinned to the
    previewed commit or package version, so importing it gets exactly these
    files, and ``url`` is where to look at it in a browser.
    """

    url: str | None = None
    source: str | None = None
    registry: Literal["github", "npm"] | None = None
    commit: str | None = None
    version: str | None = None
    kind: str | None = None
    name: str | None = None
    description: str | None = None
    files: list[PreviewFile] = Field(default_factory=list)
    manifest: str | None = None
    notes: list[str] = Field(default_factory=list)
    choices: list[SkillChoice] = Field(default_factory=list)
    components: dict[str, int] = Field(default_factory=dict)
    harnesses: list[str] | None = None


class SearchIn(BaseModel):
    """A need described in natural language."""

    query: str = Field(min_length=1, max_length=500)


class SkillHitOut(BaseModel):
    """A skill found on skills.sh; ``ref`` is what the importer takes."""

    source: str
    skill: str
    name: str
    installs: int
    ref: str
    page_url: str
    repo_url: str


class SearchOut(BaseModel):
    """Search results and the keyword queries that produced them."""

    queries: list[str]
    results: list[SkillHitOut]


class LocalIn(MetaIn):
    """Import a skill or plugin found by the local framework scan."""

    source: str = Field(min_length=1, max_length=20)
    kind: Kind
    name: str = Field(min_length=1, max_length=64)


class LocalItemOut(BaseModel):
    """A skill or plugin installed for a local agent framework."""

    source: str
    source_label: str
    kind: str
    name: str
    description: str
    imported_id: int | None


class PasteIn(MetaIn):
    """Import a pasted SKILL.md."""

    content: str = Field(min_length=1, max_length=store.MAX_TEXT_EDIT)


def ext_out(session: Session, ext: Extension, user: User, notes=()) -> ExtensionOut:
    """Serializes ``ext`` for ``user``."""
    owner = session.get(User, ext.owner_id) if ext.owner_id else None
    return ExtensionOut(
        id=ext.id,
        owner_id=ext.owner_id,
        owner_name=owner.display_name if owner else None,
        kind=ext.kind,
        name=ext.name,
        title=ext.title,
        description=ext.description,
        category=ext.category,
        visibility=ext.visibility,
        source=ext.source,
        source_url=ext.source_url,
        is_preset=ext.is_preset,
        can_edit=can_edit_extension(ext, user),
        forked_from_id=ext.forked_from_id,
        created_at=ext.created_at,
        updated_at=ext.updated_at,
        notes=list(notes),
        components=ext.components or {},
        harnesses=compat.supported_harnesses(ext.kind, ext.components),
    )


def _home(request: Request) -> Path:
    return request.app.state.settings.home


def _error(exc: store.ExtensionError) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


def _get_readable(session: Session, ext_id: int, user: User) -> Extension:
    ext = session.get(Extension, ext_id)
    if ext is None or not can_read_extension(ext, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="extension_not_found")
    return ext


def _get_editable(session: Session, ext_id: int, user: User) -> Extension:
    ext = _get_readable(session, ext_id, user)
    if not can_edit_extension(ext, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    return ext


def create_from_dir(
    session: Session,
    home: Path,
    root: Path,
    user: User,
    meta: MetaIn,
    source: str,
    source_url: str | None = None,
    kind: Kind | None = None,
) -> tuple[Extension, list[str]]:
    """Validates ``root``, stores it as a new extension and returns it with notes.

    Raises:
        HTTPException: 422 with the validation code.
    """
    try:
        notes = store.sanitize(root)
        manifest = store.read_manifest(root)
    except store.ExtensionError as exc:
        raise _error(exc) from exc
    if kind and manifest.kind != kind:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="kind_mismatch")
    ext = Extension(
        owner_id=user.id,
        kind=manifest.kind,
        name=manifest.name,
        title=manifest.name,
        description=manifest.description,
        category=meta.category.strip(),
        visibility=meta.visibility,
        source=source,
        source_url=source_url,
    )
    session.add(ext)
    session.flush()
    store.install(root, home, ext.id)
    refresh_components(home, ext)
    session.commit()
    return ext, notes


@router.get("", response_model=list[ExtensionOut])
def list_extensions(
    session: SessionDep,
    user: CurrentUser,
    scope: Annotated[Literal["all", "mine", "market"], Query()] = "all",
    kind: Kind | None = None,
    category: str | None = None,
    q: str | None = None,
) -> list[ExtensionOut]:
    """Lists extensions: the user's own, the public market, or both."""
    mine = Extension.owner_id == user.id
    public = Extension.visibility == "public"
    stmt = select(Extension).where(
        mine if scope == "mine" else public if scope == "market" else or_(mine, public)
    )
    if kind:
        stmt = stmt.where(Extension.kind == kind)
    if category:
        stmt = stmt.where(Extension.category == category)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Extension.name.ilike(like),
                Extension.title.ilike(like),
                Extension.description.ilike(like),
            )
        )
    stmt = stmt.order_by(Extension.preset_key.is_(None), Extension.updated_at.desc())
    return [ext_out(session, e, user) for e in session.scalars(stmt)]


@router.get("/categories")
def categories(session: SessionDep, user: CurrentUser) -> list[str]:
    """Distinct categories among extensions the user can see."""
    stmt = (
        select(Extension.category)
        .where(or_(Extension.owner_id == user.id, Extension.visibility == "public"))
        .distinct()
        .order_by(Extension.category)
    )
    return list(session.scalars(stmt))


@router.post("/import/upload", response_model=ExtensionOut, status_code=status.HTTP_201_CREATED)
async def import_upload(
    file: UploadFile,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
    category: Annotated[str, Form(min_length=1, max_length=40)] = "其他",
    visibility: Annotated[Visibility, Form()] = "private",
) -> ExtensionOut:
    """Imports a ``.zip`` / ``.skill`` archive containing a skill or plugin."""
    data = await file.read(store.MAX_ARCHIVE + 1)
    home = _home(request)
    tmp = store.staging_dir(home)
    try:
        try:
            root = store.extract_zip(data, tmp)
        except store.ExtensionError as exc:
            raise _error(exc) from exc
        meta = MetaIn(category=category, visibility=visibility)
        ext, notes = create_from_dir(session, home, root, user, meta, "upload")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return ext_out(session, ext, user, notes)


_SCRIPT_SUFFIXES = {
    ".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php",
    ".ps1", ".bat", ".cmd", ".exe", ".bin",
}  # fmt: skip


def is_script(path: str) -> bool:
    """Whether ``path`` looks like code the agent could run."""
    p = PurePosixPath(path)
    return p.parts[0] in ("scripts", "bin") or p.suffix.lower() in _SCRIPT_SUFFIXES


@dataclass
class _Fetched:
    """A downloaded source and the folder chosen in it."""

    src: sources.SkillSource
    data: store.Tarball
    folder: str
    at: str | None
    """Commit (GitHub) or resolved version (npm), when known."""


async def _download_source(state, src: sources.SkillSource):
    """Returns ``(tarball, scan, commit-or-version)`` for a parsed source."""
    if src.npm:
        data, version = await state.npm_fetcher(src.npm, src.ref)
        return data, sources.scan_tarball(data), version
    data = await state.github_fetcher(src.owner, src.repo, src.ref)
    scan = sources.scan_tarball(data)
    return data, scan, scan.commit


async def fetch_source(state, raw: str) -> _Fetched:
    """Downloads a GitHub or npm source and picks the folder to import.

    Args:
        state: The app state (holds the GitHub and npm fetchers).
        raw: Anything :func:`sources.parse_source` accepts.

    Raises:
        store.ExtensionError: Bad source, failed download, unknown skill, or
            :class:`sources.ManySkills` (its ``commit`` holds the npm version
            for packages).
    """
    src = sources.parse_source(raw)
    data, scan, at = await _download_source(state, src)
    if src.npm:
        scan.commit = at
    folder = sources.pick_folder(src, scan)
    return _Fetched(src, data, folder, at)


async def preview_source(state, raw: str) -> PreviewOut:
    """What importing ``raw`` would add, without saving anything.

    Raises:
        store.ExtensionError: Bad source, failed download or invalid content.
    """
    try:
        got = await fetch_source(state, raw)
    except sources.ManySkills as exc:
        src = sources.parse_source(raw)
        return PreviewOut(
            choices=[
                SkillChoice(
                    path=s.path,
                    name=s.name,
                    description=s.description,
                    source=s.source or src.pinned(exc.commit, s.path),
                    kind=s.kind,
                )
                for s in exc.skills
            ]
        )
    tmp = store.staging_dir(state.settings.home)
    try:
        root = store.extract_tar_subdir(got.data, got.folder, tmp)
        notes = store.sanitize(root)
        manifest = store.read_manifest(root)
        name = "SKILL.md" if manifest.kind == "skill" else ".claude-plugin/plugin.json"
        text = store.read_text(root / name) or ""
        files = [
            PreviewFile(path=f["path"], size=f["size"], script=is_script(f["path"]))
            for f in store.file_tree(root)
        ]
        parts = compat.components(root, manifest.kind)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    npm = got.src.npm is not None
    return PreviewOut(
        url=got.src.web_url(got.at, got.folder),
        source=got.src.pinned(got.at, got.folder),
        registry="npm" if npm else "github",
        commit=None if npm else got.at,
        version=got.at if npm else None,
        kind=manifest.kind,
        name=manifest.name,
        description=manifest.description,
        files=files,
        manifest=text[:MAX_PREVIEW],
        notes=notes,
        components=parts,
        harnesses=compat.supported_harnesses(manifest.kind, parts),
    )


async def install_source(
    state, session: Session, user: User, raw: str, meta: MetaIn
) -> tuple[Extension, list[str]]:
    """Downloads ``raw`` and installs it as an extension owned by ``user``.

    Raises:
        store.ExtensionError: Bad source, failed download or several choices.
        HTTPException: 422 when the folder is not a valid skill or plugin.
    """
    home = state.settings.home
    got = await fetch_source(state, raw)
    if got.src.npm:
        origin, url = "npm", got.src.web_url(got.at, got.folder)
    else:
        origin, url = "github", got.src.web_url(None, got.folder)
    tmp = store.staging_dir(home)
    try:
        root = store.extract_tar_subdir(got.data, got.folder, tmp)
        return create_from_dir(session, home, root, user, meta, origin, url)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@router.post("/import/preview", response_model=PreviewOut)
async def preview_github(body: SourceIn, request: Request, user: CurrentUser) -> PreviewOut:
    """Shows what importing a GitHub or npm source would add; saves nothing.

    Accepts the same sources as the import, including pasted ``npx skills
    add`` and npm commands. Hooks are stripped exactly as on import.
    """
    try:
        return await preview_source(request.app.state, body.source)
    except store.ExtensionError as exc:
        raise _error(exc) from exc


@router.post("/import/github", response_model=ExtensionOut, status_code=status.HTTP_201_CREATED)
async def import_github(
    body: GithubIn, request: Request, session: SessionDep, user: CurrentUser
) -> ExtensionOut:
    """Imports a skill or plugin from GitHub or npm (see :class:`GithubIn`)."""
    try:
        ext, notes = await install_source(request.app.state, session, user, body.url, body)
    except store.ExtensionError as exc:
        raise _error(exc) from exc
    return ext_out(session, ext, user, notes)


@router.post("/search", response_model=SearchOut)
async def search_open_skills(body: SearchIn, request: Request, user: CurrentUser) -> SearchOut:
    """Finds open-source skills on skills.sh for a described need.

    Nothing is installed; each hit's ``ref`` goes to the import preview.
    """
    try:
        queries, hits = await search.find_skills(
            request.app.state, body.query, request.app.state.skill_searcher
        )
    except search.SearchError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return SearchOut(queries=queries, results=[SkillHitOut(**h) for h in hits])


@router.post("/import/paste", response_model=ExtensionOut, status_code=status.HTTP_201_CREATED)
def import_paste(
    body: PasteIn, request: Request, session: SessionDep, user: CurrentUser
) -> ExtensionOut:
    """Creates a one-file skill from pasted SKILL.md text."""
    home = _home(request)
    tmp = store.staging_dir(home)
    try:
        store.write_skill_md(tmp, body.content)
        ext, notes = create_from_dir(session, home, tmp, user, body, "paste", kind="skill")
    except store.ExtensionError as exc:
        raise _error(exc) from exc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return ext_out(session, ext, user, notes)


def _local_url(item: local.LocalItem) -> str:
    return f"local:{item.source}/{item.kind}/{item.name}"


@router.get("/local", response_model=list[LocalItemOut])
def list_local(session: SessionDep, admin: AdminUser) -> list[LocalItemOut]:
    """Lists skills and plugins installed for local agent frameworks.

    Covers Claude Code, Codex, opencode, Cursor, Gemini CLI and Antigravity on
    the server host. Admin only, because it reads the host's home directory.
    """
    items = local.scan()
    urls = [_local_url(i) for i in items]
    imported = dict(
        session.execute(
            select(Extension.source_url, Extension.id).where(
                Extension.owner_id == admin.id,
                Extension.source == "local",
                Extension.source_url.in_(urls),
            )
        ).all()
    )
    return [
        LocalItemOut(
            source=i.source,
            source_label=local.SOURCE_LABELS[i.source],
            kind=i.kind,
            name=i.name,
            description=i.description,
            imported_id=imported.get(url),
        )
        for i, url in zip(items, urls, strict=True)
    ]


@router.post("/import/local", response_model=ExtensionOut, status_code=status.HTTP_201_CREATED)
def import_local(
    body: LocalIn, request: Request, session: SessionDep, admin: AdminUser
) -> ExtensionOut:
    """Imports one item found by the local scan.

    The item is re-resolved by scanning, so no client-supplied path is read.
    """
    home = _home(request)
    tmp = store.staging_dir(home)
    try:
        try:
            item = local.find(body.source, body.kind, body.name)
            root = tmp / "item"
            local.copy_item(item.path, root)
        except store.ExtensionError as exc:
            raise _error(exc) from exc
        ext, notes = create_from_dir(
            session, home, root, admin, body, "local", _local_url(item), kind=body.kind
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return ext_out(session, ext, admin, notes)


@router.get("/{ext_id}", response_model=ExtensionDetail)
def get_extension(
    ext_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> ExtensionDetail:
    """Returns one extension with its file list."""
    ext = _get_readable(session, ext_id, user)
    files = store.file_tree(store.extension_dir(_home(request), ext.id))
    return ExtensionDetail(**ext_out(session, ext, user).model_dump(), files=files)


@router.patch("/{ext_id}", response_model=ExtensionOut)
def update_extension(
    ext_id: int, body: ExtensionPatch, session: SessionDep, user: CurrentUser
) -> ExtensionOut:
    """Updates market metadata."""
    ext = _get_editable(session, ext_id, user)
    for name, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(ext, name, value.strip() if isinstance(value, str) else value)
    if ext.is_preset:
        ext.visibility = "public"
    session.commit()
    return ext_out(session, ext, user)


@router.delete("/{ext_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_extension(ext_id: int, request: Request, session: SessionDep, user: CurrentUser) -> None:
    """Deletes an extension the user owns; it is unmounted from every bot."""
    ext = _get_readable(session, ext_id, user)
    if ext.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    session.delete(ext)
    session.commit()
    store.remove(_home(request), ext_id)


@router.post("/{ext_id}/fork", response_model=ExtensionOut, status_code=status.HTTP_201_CREATED)
def fork_extension(
    ext_id: int, request: Request, session: SessionDep, user: CurrentUser
) -> ExtensionOut:
    """Copies a visible extension into the user's own."""
    ext = _get_readable(session, ext_id, user)
    copy = copy_extension(session, _home(request), ext, user)
    session.commit()
    return ext_out(session, copy, user)


@router.get("/{ext_id}/download")
def download(ext_id: int, request: Request, session: SessionDep, user: CurrentUser) -> Response:
    """Downloads the extension as a zip."""
    ext = _get_readable(session, ext_id, user)
    data = store.zip_folder(store.extension_dir(_home(request), ext.id), ext.name)
    return Response(
        data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{ext.name}.zip"'},
    )


def _file_path(request: Request, ext: Extension, path: str) -> Path:
    try:
        return store.resolve_file(store.extension_dir(_home(request), ext.id), path)
    except store.ExtensionError as exc:
        raise _error(exc) from exc


@router.get("/{ext_id}/files/{path:path}", response_model=FileContent)
def read_file(
    ext_id: int, path: str, request: Request, session: SessionDep, user: CurrentUser
) -> FileContent:
    """Returns a file's text (``content`` is ``None`` for binary files)."""
    ext = _get_readable(session, ext_id, user)
    target = _file_path(request, ext, path)
    if not target.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="file_not_found")
    return FileContent(path=path, content=store.read_text(target))


@router.put("/{ext_id}/files/{path:path}", response_model=ExtensionOut)
def write_file(
    ext_id: int,
    path: str,
    body: FileIn,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
) -> ExtensionOut:
    """Replaces or creates a text file, then re-reads the manifest.

    A change that breaks the manifest (e.g. removes the SKILL.md name) is
    rolled back and rejected. Plugin hooks cannot be added.
    """
    ext = _get_editable(session, ext_id, user)
    if ext.is_preset:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="preset_files_readonly")
    root = store.extension_dir(_home(request), ext.id)
    target = _file_path(request, ext, path)
    rel = target.relative_to(root.resolve()).parts
    if not rel or rel[0] == "hooks":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="unsafe_path")
    old = target.read_bytes() if target.is_file() else None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding="utf-8")
    try:
        store.sanitize(root)
        manifest = store.read_manifest(root)
        if manifest.kind != ext.kind:
            raise store.ExtensionError("kind_mismatch")
    except store.ExtensionError as exc:
        if old is None:
            target.unlink()
        else:
            target.write_bytes(old)
        raise _error(exc) from exc
    ext.name, ext.description = manifest.name, manifest.description
    refresh_components(_home(request), ext)
    ext.updated_at = utcnow()
    session.commit()
    return ext_out(session, ext, user)


@router.delete("/{ext_id}/files/{path:path}", response_model=ExtensionOut)
def delete_file(
    ext_id: int, path: str, request: Request, session: SessionDep, user: CurrentUser
) -> ExtensionOut:
    """Deletes a file other than the manifest."""
    ext = _get_editable(session, ext_id, user)
    if ext.is_preset:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="preset_files_readonly")
    target = _file_path(request, ext, path)
    if path in ("SKILL.md", ".claude-plugin/plugin.json"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="manifest_required")
    if not target.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="file_not_found")
    target.unlink()
    refresh_components(_home(request), ext)
    ext.updated_at = utcnow()
    session.commit()
    return ext_out(session, ext, user)
