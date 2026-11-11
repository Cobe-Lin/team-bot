"""Environment variable API. Plaintext values are write-only."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.crypto import Cipher
from team_bot.envvars.service import (
    NAME_RE,
    clean_group,
    decrypt_value,
    encrypt_value,
    get_cipher,
    looks_sensitive,
    mask,
)
from team_bot.models import EnvVar
from team_bot.projects.access import get_accessible_project

router = APIRouter(prefix="/api/env-vars", tags=["env-vars"])
CipherDep = Annotated[Cipher, Depends(get_cipher)]


class EnvVarIn(BaseModel):
    """Create request. ``sensitive`` defaults to a guess from the name."""

    name: str
    value: str = Field(max_length=65_536)
    sensitive: bool | None = None
    description: str = Field(default="", max_length=500)
    project_id: int | None = None
    group: str = Field(default="", max_length=64)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError("invalid variable name")
        return v


class EnvVarPatch(BaseModel):
    """Partial update; ``value`` is replaced only when given."""

    value: str | None = Field(default=None, max_length=65_536)
    sensitive: bool | None = None
    description: str | None = Field(default=None, max_length=500)
    group: str | None = Field(default=None, max_length=64)


class BulkItem(BaseModel):
    """One variable of a bulk import."""

    name: str
    value: str = Field(max_length=65_536)
    sensitive: bool | None = None
    description: str = Field(default="", max_length=500)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError("invalid variable name")
        return v


class BulkIn(BaseModel):
    """Several variables at once, e.g. pasted from a ``.env`` file.

    Attributes:
        project_id: Scope for every item; ``None`` for user-global.
        group: Group every item joins, ``""`` for none.
        overwrite: Replace existing variables of the same name in this scope
            (value, sensitivity, description and group); otherwise skip them.
    """

    items: list[BulkItem] = Field(min_length=1, max_length=200)
    project_id: int | None = None
    group: str = Field(default="", max_length=64)
    overwrite: bool = False


class EnvVarOut(BaseModel):
    """An env var; only non-sensitive values are returned in plain text."""

    id: int
    name: str
    scope: str
    project_id: int | None
    sensitive: bool
    description: str
    group: str
    masked_value: str
    value: str | None
    created_at: datetime
    updated_at: datetime


def _out(cipher: Cipher, var: EnvVar) -> EnvVarOut:
    plain = decrypt_value(cipher, var)
    return EnvVarOut(
        id=var.id,
        name=var.name,
        scope=var.scope,
        project_id=var.project_id,
        sensitive=var.sensitive,
        description=var.description,
        group=var.group_name,
        masked_value=mask(plain, var.sensitive),
        value=None if var.sensitive else plain,
        created_at=var.created_at,
        updated_at=var.updated_at,
    )


def _get_owned(session, var_id: int, user) -> EnvVar:
    var = session.get(EnvVar, var_id)
    if var is None or var.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="env_var_not_found")
    return var


def _ensure_unique(session, user_id: int, project_id: int | None, name: str) -> None:
    clash = session.scalar(
        select(EnvVar.id).where(
            EnvVar.owner_id == user_id,
            EnvVar.project_id.is_(None) if project_id is None else EnvVar.project_id == project_id,
            EnvVar.name == name,
        )
    )
    if clash is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="env_var_exists")


@router.get("", response_model=list[EnvVarOut])
def list_env_vars(
    session: SessionDep, user: CurrentUser, cipher: CipherDep, project_id: int | None = None
) -> list[EnvVarOut]:
    """Lists the user's variables; filter to one project with ``project_id``."""
    stmt = select(EnvVar).where(EnvVar.owner_id == user.id)
    if project_id is not None:
        stmt = stmt.where(EnvVar.project_id == project_id)
    stmt = stmt.order_by(EnvVar.project_id.is_not(None), EnvVar.name)
    return [_out(cipher, v) for v in session.scalars(stmt)]


@router.post("", response_model=EnvVarOut, status_code=status.HTTP_201_CREATED)
def create_env_var(
    body: EnvVarIn, session: SessionDep, user: CurrentUser, cipher: CipherDep
) -> EnvVarOut:
    """Stores a new encrypted variable."""
    if body.project_id is not None:
        get_accessible_project(session, body.project_id, user)
    _ensure_unique(session, user.id, body.project_id, body.name)
    var = EnvVar(
        owner_id=user.id,
        project_id=body.project_id,
        name=body.name,
        encrypted_value=encrypt_value(cipher, body.value),
        sensitive=looks_sensitive(body.name) if body.sensitive is None else body.sensitive,
        description=body.description,
        group_name=clean_group(body.group),
    )
    session.add(var)
    session.commit()
    return _out(cipher, var)


class BulkOut(BaseModel):
    """What a bulk import did."""

    created: list[EnvVarOut]
    updated: list[EnvVarOut]
    skipped: list[str]


@router.post("/bulk", response_model=BulkOut)
def bulk_env_vars(
    body: BulkIn, session: SessionDep, user: CurrentUser, cipher: CipherDep
) -> BulkOut:
    """Creates (and with ``overwrite`` updates) several variables in one scope.

    All or nothing: a duplicate name within the request fails the whole
    import before anything is written.
    """
    names = [i.name for i in body.items]
    if len(set(names)) != len(names):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="env_var_duplicate")
    if body.project_id is not None:
        get_accessible_project(session, body.project_id, user)
    group = clean_group(body.group)
    scope = (
        EnvVar.project_id.is_(None)
        if body.project_id is None
        else EnvVar.project_id == body.project_id
    )
    existing = {
        v.name: v
        for v in session.scalars(
            select(EnvVar).where(EnvVar.owner_id == user.id, scope, EnvVar.name.in_(names))
        )
    }
    created, updated, skipped = [], [], []
    for item in body.items:
        sensitive = looks_sensitive(item.name) if item.sensitive is None else item.sensitive
        var = existing.get(item.name)
        if var is not None and not body.overwrite:
            skipped.append(item.name)
            continue
        if var is None:
            var = EnvVar(owner_id=user.id, project_id=body.project_id, name=item.name)
            session.add(var)
            created.append(var)
        else:
            updated.append(var)
        var.encrypted_value = encrypt_value(cipher, item.value)
        var.sensitive = sensitive
        var.description = item.description
        var.group_name = group
    session.commit()
    return BulkOut(
        created=[_out(cipher, v) for v in created],
        updated=[_out(cipher, v) for v in updated],
        skipped=skipped,
    )


@router.patch("/{var_id}", response_model=EnvVarOut)
def update_env_var(
    var_id: int, body: EnvVarPatch, session: SessionDep, user: CurrentUser, cipher: CipherDep
) -> EnvVarOut:
    """Updates a variable's value, sensitivity or description."""
    var = _get_owned(session, var_id, user)
    if body.value is not None:
        var.encrypted_value = encrypt_value(cipher, body.value)
    if body.sensitive is not None:
        var.sensitive = body.sensitive
    if body.description is not None:
        var.description = body.description
    if body.group is not None:
        var.group_name = clean_group(body.group)
    session.commit()
    return _out(cipher, var)


@router.delete("/{var_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_env_var(var_id: int, session: SessionDep, user: CurrentUser) -> None:
    """Deletes a variable and its bot bindings."""
    session.delete(_get_owned(session, var_id, user))
    session.commit()
