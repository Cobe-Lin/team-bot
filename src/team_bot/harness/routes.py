"""Harness discovery API."""

from fastapi import APIRouter, Request

from team_bot.auth.deps import CurrentUser

router = APIRouter(prefix="/api/harnesses", tags=["harnesses"])


@router.get("")
async def list_harnesses(request: Request, _: CurrentUser, refresh: bool = False) -> list[dict]:
    """Lists drivers with availability, models and reasoning efforts."""
    return await request.app.state.harnesses.describe(refresh=refresh)
