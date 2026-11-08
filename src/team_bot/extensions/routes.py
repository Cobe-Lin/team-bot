"""Skill and plugin market API."""

import shutil
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from team_bot.auth.deps import AdminUser, CurrentUser, SessionDep
from team_bot.db import utcnow
from team_bot.extensions import local, store
from team_bot.extensions.service import (
    can_edit_extension,
    can_read_extension,
    copy_extension,
)
from team_bot.models import Extension, User

router = APIRouter(prefix="/api/extensions", tags=["extensions"])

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
    """Import from a GitHub repository or folder URL."""

    url: str = Field(min_length=1, max_length=500)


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


@router.post("/import/github", response_model=ExtensionOut, status_code=status.HTTP_201_CREATED)
async def import_github(
    body: GithubIn, request: Request, session: SessionDep, user: CurrentUser
) -> ExtensionOut:
    """Imports a skill or plugin from a GitHub repository or sub-folder URL."""
    home = _home(request)
    try:
        owner, repo, ref, path = store.parse_github_url(body.url)
        data = await request.app.state.github_fetcher(owner, repo, ref)
    except store.ExtensionError as exc:
        raise _error(exc) from exc
    tmp = store.staging_dir(home)
    try:
        try:
            root = store.extract_tar_subdir(data, path, tmp)
        except store.ExtensionError as exc:
            raise _error(exc) from exc
        ext, notes = create_from_dir(session, home, root, user, body, "github", body.url.strip())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return ext_out(session, ext, user, notes)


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

    Covers Claude Code, Codex, opencode, Cursor and Gemini CLI on the server
    host. Admin only, because it reads the host's home directory.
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
    ext.updated_at = utcnow()
    session.commit()
    return ext_out(session, ext, user)
