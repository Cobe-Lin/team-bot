"""Admin-only HTTP endpoints for member AI token usage statistics."""

import csv
import io

from fastapi import APIRouter, HTTPException, Query, Response, status

from team_bot.auth.deps import AdminUser, SessionDep
from team_bot.usage.service import build_member_detail, build_usage_summary, resolve_zone

router = APIRouter(prefix="/api/admin/usage", tags=["admin-usage"])


@router.get("/summary")
def usage_summary(
    _: AdminUser,
    session: SessionDep,
    days: int = Query(default=30, ge=0, le=365),
    tz: str = Query(default="Asia/Shanghai", max_length=64),
    harness: str | None = Query(default=None, max_length=32),
    source: str | None = Query(default=None, max_length=24),
    user_id: int | None = Query(default=None, ge=0),
) -> dict:
    """Returns team-wide AI token usage KPIs, daily trends and member rankings.

    Restricted to administrators.
    """
    return build_usage_summary(
        session,
        days=days,
        tz=tz,
        harness=harness or None,
        source=source or None,
        user_id=user_id,
    )


@router.get("/members/{user_id}")
def member_usage_detail(
    user_id: int,
    _: AdminUser,
    session: SessionDep,
    days: int = Query(default=30, ge=0, le=365),
    tz: str = Query(default="Asia/Shanghai", max_length=64),
    harness: str | None = Query(default=None, max_length=32),
    source: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    """Returns detailed token usage breakdown and recent metadata for one member.

    Pass ``user_id=0`` to inspect unattributed system runs. Restricted to
    administrators.
    """
    if user_id < 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="user_not_found")
    detail = build_member_detail(
        session,
        user_id,
        days=days,
        tz=tz,
        harness=harness or None,
        source=source or None,
        limit=limit,
    )
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="user_not_found")
    return detail


@router.get("/export.csv")
def export_usage_csv(
    _: AdminUser,
    session: SessionDep,
    days: int = Query(default=30, ge=0, le=365),
    tz: str = Query(default="Asia/Shanghai", max_length=64),
    harness: str | None = Query(default=None, max_length=32),
    source: str | None = Query(default=None, max_length=24),
) -> Response:
    """Exports the member token usage leaderboard as a UTF-8 BOM CSV file.

    Restricted to administrators.
    """
    zone, _ = resolve_zone(tz)
    summary = build_usage_summary(
        session,
        days=days,
        tz=tz,
        harness=harness or None,
        source=source or None,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "成员",
            "邮箱",
            "角色",
            "总 Token",
            "输入 Token",
            "输出 Token",
            "缓存读取 Token",
            "调用次数",
            "单次平均 Token",
            "已记录费用 (USD)",
            "用量占比 (%)",
            "最常用 Bot",
            "最常用引擎",
            "最近活跃时间",
        ]
    )
    for m in summary["members"]:
        last_active = (
            m["last_active_at"].astimezone(zone).strftime("%Y-%m-%d %H:%M:%S")
            if m["last_active_at"]
            else ""
        )
        writer.writerow(
            [
                m["display_name"],
                m["email"],
                "管理员" if m["is_admin"] else "成员",
                m["total_tokens"],
                m["input_tokens"],
                m["output_tokens"],
                m["cache_read_tokens"],
                m["turns"],
                m["avg_tokens_per_turn"],
                f"{m['cost_usd']:.6f}" if m["cost_usd"] else "0",
                f"{m['share'] * 100:.2f}",
                m["top_bot"] or "",
                m["top_harness"] or "",
                last_active,
            ]
        )
    period = f"{days}d" if days > 0 else "all"
    filename = f"team-bot-token-usage-{period}.csv"
    return Response(
        content=("\ufeff" + buf.getvalue()).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
