"""Spec market API."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_, select

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.models import Spec, User
from team_bot.specs.presets import apply_spec_preset, load_presets

router = APIRouter(prefix="/api/specs", tags=["specs"])

Visibility = Literal["private", "public"]


class SpecIn(BaseModel):
    """Fields accepted when creating or replacing a spec."""

    title: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=40)
    description: str = Field(default="", max_length=500)
    content: str = Field(min_length=1, max_length=100_000)
    visibility: Visibility = "private"

    @field_validator("title", "category")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class SpecPatch(BaseModel):
    """Partial update; omitted fields are unchanged."""

    title: str | None = Field(default=None, min_length=1, max_length=120)
    category: str | None = Field(default=None, min_length=1, max_length=40)
    description: str | None = Field(default=None, max_length=500)
    content: str | None = Field(default=None, min_length=1, max_length=100_000)
    visibility: Visibility | None = None


class SpecOut(BaseModel):
    """A spec as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: int | None
    owner_name: str | None = None
    title: str
    category: str
    description: str
    content: str
    visibility: str
    is_preset: bool
    can_edit: bool = False
    forked_from_id: int | None
    created_at: datetime
    updated_at: datetime


def can_read_spec(spec: Spec, user: User) -> bool:
    """Whether ``user`` may view (and therefore mount) ``spec``."""
    return spec.visibility == "public" or spec.owner_id == user.id


def can_edit_spec(spec: Spec, user: User) -> bool:
    """Owners edit their specs; admins also edit the built-in templates."""
    return spec.owner_id == user.id or (spec.is_preset and user.is_admin)


def _out(session, spec: Spec, user: User) -> SpecOut:
    out = SpecOut.model_validate(spec)
    out.can_edit = can_edit_spec(spec, user)
    if spec.owner_id is not None:
        owner = session.get(User, spec.owner_id)
        out.owner_name = owner.display_name if owner else None
    return out


def _get_readable(session, spec_id: int, user: User) -> Spec:
    spec = session.get(Spec, spec_id)
    if spec is None or not can_read_spec(spec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="spec_not_found")
    return spec


def _get_owned(session, spec_id: int, user: User) -> Spec:
    spec = _get_readable(session, spec_id, user)
    if spec.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    return spec


def _get_editable(session, spec_id: int, user: User) -> Spec:
    spec = _get_readable(session, spec_id, user)
    if not can_edit_spec(spec, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_owner")
    return spec


@router.get("", response_model=list[SpecOut])
def list_specs(
    session: SessionDep,
    user: CurrentUser,
    scope: Annotated[Literal["all", "mine", "market"], Query()] = "all",
    category: str | None = None,
    q: str | None = None,
) -> list[SpecOut]:
    """Lists specs visible to the user.

    ``mine`` returns the user's own; ``market`` returns public specs and
    templates; ``all`` returns both.
    """
    stmt = select(Spec)
    if scope == "mine":
        stmt = stmt.where(Spec.owner_id == user.id)
    elif scope == "market":
        stmt = stmt.where(Spec.visibility == "public")
    else:
        stmt = stmt.where(or_(Spec.visibility == "public", Spec.owner_id == user.id))
    if category:
        stmt = stmt.where(Spec.category == category)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Spec.title.ilike(like), Spec.description.ilike(like)))
    stmt = stmt.order_by(Spec.preset_key.is_(None), Spec.updated_at.desc())
    return [_out(session, s, user) for s in session.scalars(stmt)]


@router.get("/categories", response_model=list[str])
def list_categories(session: SessionDep, user: CurrentUser) -> list[str]:
    """Returns categories of specs visible to the user, plus the defaults."""
    defaults = ["需求文档", "数据分析报告", "编程"]
    rows = session.scalars(
        select(Spec.category)
        .where(or_(Spec.visibility == "public", Spec.owner_id == user.id))
        .distinct()
    )
    return defaults + sorted(set(rows) - set(defaults))


@router.post("", response_model=SpecOut, status_code=status.HTTP_201_CREATED)
def create_spec(body: SpecIn, session: SessionDep, user: CurrentUser) -> SpecOut:
    """Creates a spec owned by the user."""
    spec = Spec(owner_id=user.id, **body.model_dump())
    session.add(spec)
    session.commit()
    return _out(session, spec, user)


@router.get("/{spec_id}", response_model=SpecOut)
def get_spec(spec_id: int, session: SessionDep, user: CurrentUser) -> SpecOut:
    """Returns one visible spec."""
    return _out(session, _get_readable(session, spec_id, user), user)


@router.patch("/{spec_id}", response_model=SpecOut)
def update_spec(spec_id: int, body: SpecPatch, session: SessionDep, user: CurrentUser) -> SpecOut:
    """Updates the user's own spec, or a built-in template for admins.

    Templates stay public: their visibility cannot be changed.
    """
    spec = _get_editable(session, spec_id, user)
    for key, value in body.model_dump(exclude_unset=True).items():
        if key == "visibility" and spec.is_preset:
            continue
        if value is not None:
            setattr(spec, key, value.strip() if key in ("title", "category") else value)
    session.commit()
    return _out(session, spec, user)


@router.delete("/{spec_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_spec(spec_id: int, session: SessionDep, user: CurrentUser) -> None:
    """Deletes the user's own spec; bots using it simply stop mounting it."""
    session.delete(_get_owned(session, spec_id, user))
    session.commit()


@router.post("/{spec_id}/reset", response_model=SpecOut)
def reset_spec(spec_id: int, session: SessionDep, user: CurrentUser) -> SpecOut:
    """Restores a built-in template to the shipped text (admins only)."""
    spec = _get_editable(session, spec_id, user)
    preset = load_presets("specs").get(spec.preset_key or "")
    if preset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="preset_not_found")
    apply_spec_preset(spec, *preset)
    session.commit()
    return _out(session, spec, user)


@router.post("/{spec_id}/fork", response_model=SpecOut, status_code=status.HTTP_201_CREATED)
def fork_spec(spec_id: int, session: SessionDep, user: CurrentUser) -> SpecOut:
    """Copies a visible spec into a private spec owned by the user."""
    src = _get_readable(session, spec_id, user)
    spec = Spec(
        owner_id=user.id,
        title=src.title,
        category=src.category,
        description=src.description,
        content=src.content,
        visibility="private",
        forked_from_id=src.id,
    )
    session.add(spec)
    session.commit()
    return _out(session, spec, user)
