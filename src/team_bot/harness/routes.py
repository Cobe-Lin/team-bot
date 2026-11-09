"""Harness discovery and installation API."""

from fastapi import APIRouter, HTTPException, Request

from team_bot.auth.deps import AdminUser, CurrentUser

router = APIRouter(prefix="/api/harnesses", tags=["harnesses"])


@router.get("")
async def list_harnesses(request: Request, _: CurrentUser, refresh: bool = False) -> list[dict]:
    """Lists drivers with availability, models, efforts and how to install them.

    ``install_command`` is set when the harness can be installed from the UI
    (not when its CLI is present but broken, which needs repairing instead),
    ``login_hint`` says what to do after installing, and ``install`` is the
    latest install job, if any.
    """
    installer = request.app.state.installer
    result = []
    for info in await request.app.state.harnesses.describe(refresh=refresh):
        recipe = installer.recipes.get(info["name"])
        job = installer.jobs.get(info["name"])
        result.append(
            info
            | {
                "install_command": recipe.command if recipe and not info["found"] else None,
                "login_hint": recipe.login if recipe else None,
                "install": job.as_dict() if job else None,
            }
        )
    return result


@router.post("/{name}/install", status_code=202)
async def install_harness(name: str, request: Request, _: AdminUser) -> dict:
    """Starts installing a harness CLI on the server (admins only).

    Returns the job right away; poll ``GET /{name}/install`` for its output.
    Starting while an install of the same harness runs returns that install.
    """
    state = request.app.state
    if state.harnesses.get(name) is None or name not in state.installer.recipes:
        raise HTTPException(404, "这个 Harness 不支持一键安装")
    return state.installer.start(name, state.harnesses).as_dict()


@router.get("/{name}/install")
async def install_status(name: str, request: Request, _: AdminUser) -> dict:
    """Returns the latest install job of ``name`` with its output."""
    job = request.app.state.installer.jobs.get(name)
    if job is None:
        raise HTTPException(404, "没有安装记录")
    return job.as_dict()
