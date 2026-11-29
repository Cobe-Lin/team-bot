"""Recording and aggregating AI token usage across members, bots and harnesses."""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.bots.routes import avatar_url
from team_bot.db import utcnow
from team_bot.models import Bot, Project, TokenUsageRecord, User

SOURCE_LABELS: dict[str, str] = {
    "dm": "私聊对话",
    "group": "群聊协作",
    "compact": "上下文压缩",
    "schedule": "定时任务",
    "meeting": "会议纪要",
    "skill_job": "Skill 创建",
    "memory_extract": "记忆提炼",
    "schedule_parse": "定时解析",
}

HARNESS_LABELS: dict[str, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "gemini": "Gemini CLI",
    "antigravity": "Antigravity",
    "qwen": "Qwen Code",
    "opencode": "OpenCode",
    "kimi": "Kimi Code",
    "deepseek": "DeepSeek Harness",
    "codebuddy": "CodeBuddy",
    "zcode": "ZCode",
    "fake": "Fake (测试)",
}


def harness_label(name: str) -> str:
    """Returns a display label for a harness identifier."""
    return HARNESS_LABELS.get(name, name or "未知引擎")


def source_label(source: str) -> str:
    """Returns a Chinese display label for a usage source."""
    return SOURCE_LABELS.get(source, source or "其他")


def resolve_zone(name: str | None) -> tuple[ZoneInfo, str]:
    """Resolves an IANA timezone name, falling back to ``Asia/Shanghai``."""
    raw = (name or "").strip() or "Asia/Shanghai"
    try:
        return ZoneInfo(raw), raw
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("Asia/Shanghai"), "Asia/Shanghai"


def _clean_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


def _clean_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and value >= 0:
        return float(value)
    return None


def record_usage(
    session: Session,
    *,
    user_id: int | None,
    bot_id: int | None = None,
    chat_id: int | None = None,
    project_id: int | None = None,
    message_id: int | None = None,
    source: str = "dm",
    harness: str = "",
    model: str | None = None,
    usage: dict | None = None,
    duration_ms: int | None = None,
    status: str = "done",
    created_at: datetime | None = None,
) -> TokenUsageRecord:
    """Persists one AI turn's token usage record (idempotent per ``message_id``).

    Args:
        session: Open SQLAlchemy session; the caller commits (or this helper
            adds the row to ``session`` without closing it).
        user_id: Member attributed to the turn, if any.
        bot_id: Bot taking the turn, if any.
        chat_id: Chat id, if any.
        project_id: Project id, if any.
        message_id: Reply message id; duplicate calls update in place.
        source: Call origin key (see :data:`SOURCE_LABELS`).
        harness: Harness driver name.
        model: Model identifier used for the turn.
        usage: Dict matching ``Message.meta["usage"]`` keys.
        duration_ms: Wall-clock duration in milliseconds.
        status: ``done``, ``error`` or ``interrupted``.
        created_at: Optional override timestamp (UTC).

    Returns:
        The persisted :class:`TokenUsageRecord` instance.
    """
    data = usage or {}
    inp = _clean_int(data.get("input_tokens")) or 0
    out = _clean_int(data.get("output_tokens")) or 0
    cache_r = _clean_int(data.get("cache_read_tokens")) or 0
    cache_c = _clean_int(data.get("cache_creation_tokens")) or 0
    ctx = _clean_int(data.get("context_tokens"))
    win = _clean_int(data.get("context_window"))
    cost = _clean_float(data.get("cost_usd"))

    if inp + out > 0:
        total = inp + out
        estimated = False
    elif ctx is not None and ctx > 0:
        total = ctx
        estimated = True
    else:
        total = 0
        estimated = False

    rec = None
    if message_id is not None:
        rec = session.scalar(
            select(TokenUsageRecord).where(TokenUsageRecord.message_id == message_id)
        )
    if rec is None:
        rec = TokenUsageRecord(
            user_id=user_id,
            bot_id=bot_id,
            chat_id=chat_id,
            project_id=project_id,
            message_id=message_id,
            source=(source or "dm")[:24],
            harness=(harness or "")[:32],
            model=(model or "")[:128],
            created_at=created_at or utcnow(),
        )
        session.add(rec)
    rec.input_tokens = inp
    rec.output_tokens = out
    rec.cache_read_tokens = cache_r
    rec.cache_creation_tokens = cache_c
    rec.context_tokens = ctx
    rec.context_window = win
    rec.total_tokens = total
    rec.estimated = estimated
    rec.cost_usd = cost
    rec.duration_ms = duration_ms if duration_ms is not None and duration_ms >= 0 else None
    rec.status = (status or "done")[:16]
    return rec


def _time_window(
    days: int, tz: str | None
) -> tuple[ZoneInfo, str, datetime | None, datetime, datetime | None, datetime | None, list[date]]:
    """Computes current and previous UTC boundaries and local calendar days."""
    zone, tz_name = resolve_zone(tz)
    now = utcnow()
    today = now.astimezone(zone).date()
    if days <= 0:
        return zone, tz_name, None, now, None, None, []
    start_day = today - timedelta(days=days - 1)
    start_local = datetime(start_day.year, start_day.month, start_day.day, tzinfo=zone)
    start_utc = start_local.astimezone(UTC)
    prev_start_day = start_day - timedelta(days=days)
    prev_start_local = datetime(
        prev_start_day.year, prev_start_day.month, prev_start_day.day, tzinfo=zone
    )
    prev_start_utc = prev_start_local.astimezone(UTC)
    cal_days = [start_day + timedelta(days=i) for i in range(days)]
    return zone, tz_name, start_utc, now, prev_start_utc, start_utc, cal_days


def _filter_stmt(
    *,
    start_utc: datetime | None,
    end_utc: datetime | None,
    harness: str | None = None,
    source: str | None = None,
    user_id: int | None = None,
):
    stmt = select(TokenUsageRecord)
    if start_utc is not None:
        stmt = stmt.where(TokenUsageRecord.created_at >= start_utc)
    if end_utc is not None:
        stmt = stmt.where(TokenUsageRecord.created_at < end_utc)
    if harness:
        stmt = stmt.where(TokenUsageRecord.harness == harness)
    if source:
        stmt = stmt.where(TokenUsageRecord.source == source)
    if user_id is not None:
        if user_id == 0:
            stmt = stmt.where(TokenUsageRecord.user_id.is_(None))
        else:
            stmt = stmt.where(TokenUsageRecord.user_id == user_id)
    return stmt


def _daily_series(
    rows: list[TokenUsageRecord], zone: ZoneInfo, cal_days: list[date], now_utc: datetime
) -> list[dict]:
    """Buckets records by local date, filling quiet days with zeroes."""
    buckets: dict[date, dict] = {}
    day_users: dict[date, set[int]] = defaultdict(set)
    for r in rows:
        d = r.created_at.astimezone(zone).date()
        b = buckets.setdefault(
            d,
            {
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
                "turns": 0,
            },
        )
        b["input_tokens"] += r.input_tokens
        b["output_tokens"] += r.output_tokens
        b["total_tokens"] += r.total_tokens
        if r.cost_usd is not None:
            b["cost_usd"] += r.cost_usd
        b["turns"] += 1
        if r.user_id is not None:
            day_users[d].add(r.user_id)

    if cal_days:
        days_list = cal_days
    elif buckets:
        today = now_utc.astimezone(zone).date()
        first = min(buckets)
        # Cap all-time daily chart span to at most 180 days so charts stay legible.
        floor = today - timedelta(days=179)
        start = max(first, floor)
        span = (today - start).days + 1
        days_list = [start + timedelta(days=i) for i in range(max(1, span))]
    else:
        days_list = [now_utc.astimezone(zone).date()]

    out = []
    for d in days_list:
        b = buckets.get(d)
        out.append(
            {
                "date": d.isoformat(),
                "input_tokens": b["input_tokens"] if b else 0,
                "output_tokens": b["output_tokens"] if b else 0,
                "total_tokens": b["total_tokens"] if b else 0,
                "cost_usd": round(b["cost_usd"], 6) if b else 0.0,
                "turns": b["turns"] if b else 0,
                "active_users": len(day_users.get(d, ())),
            }
        )
    return out


def _share(part: int, total: int) -> float:
    return round(part / total, 4) if total > 0 else 0.0


def _breakdowns(
    rows: list[TokenUsageRecord], bots: dict[int, Bot], grand_total: int
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Aggregates usage by harness, model, bot and source."""
    by_h: dict[str, dict] = {}
    by_m: dict[tuple[str, str], dict] = {}
    by_b: dict[int | None, dict] = {}
    by_s: dict[str, dict] = {}

    for r in rows:
        h_key = r.harness or "unknown"
        h_agg = by_h.setdefault(
            h_key,
            {
                "key": h_key,
                "label": harness_label(r.harness),
                "total_tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "turns": 0,
            },
        )
        h_agg["total_tokens"] += r.total_tokens
        h_agg["input_tokens"] += r.input_tokens
        h_agg["output_tokens"] += r.output_tokens
        h_agg["cost_usd"] += r.cost_usd or 0.0
        h_agg["turns"] += 1

        m_label = r.model or "默认模型"
        m_key = (h_key, m_label)
        m_agg = by_m.setdefault(
            m_key,
            {
                "harness": h_key,
                "harness_label": harness_label(r.harness),
                "model": m_label,
                "total_tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "turns": 0,
            },
        )
        m_agg["total_tokens"] += r.total_tokens
        m_agg["input_tokens"] += r.input_tokens
        m_agg["output_tokens"] += r.output_tokens
        m_agg["cost_usd"] += r.cost_usd or 0.0
        m_agg["turns"] += 1

        b_agg = by_b.setdefault(
            r.bot_id,
            {
                "bot_id": r.bot_id,
                "total_tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "turns": 0,
                "ctx_sum": 0,
                "ctx_count": 0,
                "harness": r.harness or "",
            },
        )
        b_agg["total_tokens"] += r.total_tokens
        b_agg["input_tokens"] += r.input_tokens
        b_agg["output_tokens"] += r.output_tokens
        b_agg["cost_usd"] += r.cost_usd or 0.0
        b_agg["turns"] += 1
        if r.context_tokens is not None:
            b_agg["ctx_sum"] += r.context_tokens
            b_agg["ctx_count"] += 1

        s_key = r.source or "dm"
        s_agg = by_s.setdefault(
            s_key,
            {
                "key": s_key,
                "label": source_label(s_key),
                "total_tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "turns": 0,
            },
        )
        s_agg["total_tokens"] += r.total_tokens
        s_agg["input_tokens"] += r.input_tokens
        s_agg["output_tokens"] += r.output_tokens
        s_agg["cost_usd"] += r.cost_usd or 0.0
        s_agg["turns"] += 1

    harnesses_out = sorted(
        (
            {
                **v,
                "cost_usd": round(v["cost_usd"], 6),
                "share": _share(v["total_tokens"], grand_total),
            }
            for v in by_h.values()
        ),
        key=lambda x: (-x["total_tokens"], -x["turns"], x["key"]),
    )
    models_out = sorted(
        (
            {
                **v,
                "cost_usd": round(v["cost_usd"], 6),
                "share": _share(v["total_tokens"], grand_total),
            }
            for v in by_m.values()
        ),
        key=lambda x: (-x["total_tokens"], -x["turns"], x["model"]),
    )
    bots_out = []
    for bid, v in by_b.items():
        bot = bots.get(bid) if bid is not None else None
        bots_out.append(
            {
                "bot_id": bid,
                "bot_name": bot.name if bot else ("已删除 Bot" if bid is not None else "系统后台"),
                "harness": bot.harness if bot else v["harness"],
                "harness_label": harness_label(bot.harness if bot else v["harness"]),
                "avatar_url": avatar_url(bot) if bot else None,
                "total_tokens": v["total_tokens"],
                "input_tokens": v["input_tokens"],
                "output_tokens": v["output_tokens"],
                "cost_usd": round(v["cost_usd"], 6),
                "turns": v["turns"],
                "avg_context_tokens": (
                    round(v["ctx_sum"] / v["ctx_count"]) if v["ctx_count"] else None
                ),
                "share": _share(v["total_tokens"], grand_total),
            }
        )
    bots_out.sort(key=lambda x: (-x["total_tokens"], -x["turns"], x["bot_name"]))

    sources_out = sorted(
        (
            {
                **v,
                "cost_usd": round(v["cost_usd"], 6),
                "share": _share(v["total_tokens"], grand_total),
            }
            for v in by_s.values()
        ),
        key=lambda x: (-x["total_tokens"], -x["turns"], x["key"]),
    )
    return harnesses_out, models_out, bots_out, sources_out


def build_usage_summary(
    session: Session,
    *,
    days: int = 30,
    tz: str | None = "Asia/Shanghai",
    harness: str | None = None,
    source: str | None = None,
    user_id: int | None = None,
) -> dict:
    """Computes team-wide AI token usage metrics, daily series and breakdowns."""
    zone, tz_name, start_utc, now_utc, prev_start, prev_end, cal_days = _time_window(days, tz)
    rows = list(
        session.scalars(
            _filter_stmt(
                start_utc=start_utc,
                end_utc=None,
                harness=harness,
                source=source,
                user_id=user_id,
            ).order_by(TokenUsageRecord.created_at.asc())
        )
    )

    users = {u.id: u for u in session.scalars(select(User).order_by(User.id.asc()))}
    verified_users = [u for u in users.values() if u.is_verified]
    bots = {b.id: b for b in session.scalars(select(Bot))}

    # Collect available filter values across the whole time range (ignoring active harness/source).
    all_in_range = (
        rows
        if not harness and not source and user_id is None
        else list(session.scalars(_filter_stmt(start_utc=start_utc, end_utc=None)))
    )
    avail_harnesses = sorted({r.harness for r in all_in_range if r.harness})
    avail_sources = sorted({r.source for r in all_in_range if r.source})

    total_tokens = sum(r.total_tokens for r in rows)
    input_tokens = sum(r.input_tokens for r in rows)
    output_tokens = sum(r.output_tokens for r in rows)
    cache_read_tokens = sum(r.cache_read_tokens for r in rows)
    cache_creation_tokens = sum(r.cache_creation_tokens for r in rows)
    cost_usd = sum(r.cost_usd for r in rows if r.cost_usd is not None)
    cost_recorded_turns = sum(1 for r in rows if r.cost_usd is not None)
    turns = len(rows)
    estimated_turns = sum(1 for r in rows if r.estimated)
    unreported_turns = sum(1 for r in rows if r.total_tokens == 0)
    active_user_ids = {r.user_id for r in rows if r.user_id is not None}
    active_bot_ids = {r.bot_id for r in rows if r.bot_id is not None}
    durations = [r.duration_ms for r in rows if r.duration_ms is not None]
    avg_duration_ms = round(sum(durations) / len(durations)) if durations else None

    previous = None
    if prev_start is not None and prev_end is not None:
        prev_rows = list(
            session.scalars(
                _filter_stmt(
                    start_utc=prev_start,
                    end_utc=prev_end,
                    harness=harness,
                    source=source,
                    user_id=user_id,
                )
            )
        )
        previous = {
            "total_tokens": sum(r.total_tokens for r in prev_rows),
            "turns": len(prev_rows),
            "cost_usd": round(sum(r.cost_usd for r in prev_rows if r.cost_usd is not None), 6),
            "active_users": len({r.user_id for r in prev_rows if r.user_id is not None}),
        }

    # Member leaderboard: include every verified user (unless filtered to a specific user_id).
    member_aggs: dict[int | None, dict] = {}
    if user_id is None:
        for u in verified_users:
            member_aggs[u.id] = _empty_member(u)
    elif user_id > 0 and user_id in users:
        member_aggs[user_id] = _empty_member(users[user_id])

    member_bot_tokens: dict[int | None, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    member_harness_tokens: dict[int | None, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for r in rows:
        uid = r.user_id
        if uid not in member_aggs:
            if uid is not None and uid in users:
                member_aggs[uid] = _empty_member(users[uid])
            else:
                member_aggs[uid] = {
                    "user_id": uid,
                    "display_name": "系统 / 未归属" if uid is None else f"已删除成员 #{uid}",
                    "email": "",
                    "is_admin": False,
                    "total_tokens": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "cost_usd": 0.0,
                    "turns": 0,
                    "estimated_turns": 0,
                    "last_active_at": None,
                }
        agg = member_aggs[uid]
        agg["total_tokens"] += r.total_tokens
        agg["input_tokens"] += r.input_tokens
        agg["output_tokens"] += r.output_tokens
        agg["cache_read_tokens"] += r.cache_read_tokens
        agg["cost_usd"] += r.cost_usd or 0.0
        agg["turns"] += 1
        if r.estimated:
            agg["estimated_turns"] += 1
        if agg["last_active_at"] is None or r.created_at > agg["last_active_at"]:
            agg["last_active_at"] = r.created_at
        if r.bot_id is not None:
            member_bot_tokens[uid][r.bot_id] += max(r.total_tokens, 1)
        if r.harness:
            member_harness_tokens[uid][r.harness] += max(r.total_tokens, 1)

    members_out = []
    for uid, agg in member_aggs.items():
        top_bot_id = (
            max(member_bot_tokens[uid].items(), key=lambda kv: kv[1])[0]
            if member_bot_tokens[uid]
            else None
        )
        top_h = (
            max(member_harness_tokens[uid].items(), key=lambda kv: kv[1])[0]
            if member_harness_tokens[uid]
            else None
        )
        top_bot = bots.get(top_bot_id).name if top_bot_id and top_bot_id in bots else None
        members_out.append(
            {
                **agg,
                "cost_usd": round(agg["cost_usd"], 6),
                "avg_tokens_per_turn": round(agg["total_tokens"] / agg["turns"])
                if agg["turns"]
                else 0,
                "share": _share(agg["total_tokens"], total_tokens),
                "top_bot": top_bot,
                "top_harness": harness_label(top_h) if top_h else None,
            }
        )
    members_out.sort(key=lambda x: (-x["total_tokens"], -x["turns"], x["display_name"].lower()))

    by_harness, by_model, by_bot, by_source = _breakdowns(rows, bots, total_tokens)
    return {
        "range": {
            "days": days,
            "tz": tz_name,
            "start_at": start_utc,
            "end_at": now_utc,
        },
        "totals": {
            "total_tokens": total_tokens,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": cache_read_tokens,
            "cache_creation_tokens": cache_creation_tokens,
            "cost_usd": round(cost_usd, 6),
            "cost_recorded_turns": cost_recorded_turns,
            "turns": turns,
            "estimated_turns": estimated_turns,
            "unreported_turns": unreported_turns,
            "active_users": len(active_user_ids),
            "total_users": len(verified_users),
            "active_bots": len(active_bot_ids),
            "avg_tokens_per_turn": round(total_tokens / turns) if turns else 0,
            "avg_duration_ms": avg_duration_ms,
        },
        "previous": previous,
        "daily": _daily_series(rows, zone, cal_days, now_utc),
        "members": members_out,
        "by_harness": by_harness,
        "by_model": by_model,
        "by_bot": by_bot,
        "by_source": by_source,
        "filters": {
            "harnesses": [{"value": h, "label": harness_label(h)} for h in avail_harnesses],
            "sources": [{"value": s, "label": source_label(s)} for s in avail_sources],
        },
    }


def _empty_member(user: User) -> dict:
    return {
        "user_id": user.id,
        "display_name": user.display_name,
        "email": user.email,
        "is_admin": user.is_admin,
        "total_tokens": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cost_usd": 0.0,
        "turns": 0,
        "estimated_turns": 0,
        "last_active_at": None,
    }


def build_member_detail(
    session: Session,
    user_id: int,
    *,
    days: int = 30,
    tz: str | None = "Asia/Shanghai",
    harness: str | None = None,
    source: str | None = None,
    limit: int = 50,
) -> dict | None:
    """Computes detailed usage drill-down for one member (``user_id=0`` = unassigned)."""
    user = session.get(User, user_id) if user_id > 0 else None
    if user_id > 0 and user is None:
        return None
    zone, tz_name, start_utc, now_utc, _, _, cal_days = _time_window(days, tz)
    rows = list(
        session.scalars(
            _filter_stmt(
                start_utc=start_utc,
                end_utc=None,
                harness=harness,
                source=source,
                user_id=user_id,
            ).order_by(TokenUsageRecord.created_at.desc(), TokenUsageRecord.id.desc())
        )
    )
    bots = {b.id: b for b in session.scalars(select(Bot))}
    projects = {p.id: p.name for p in session.scalars(select(Project))}

    total_tokens = sum(r.total_tokens for r in rows)
    input_tokens = sum(r.input_tokens for r in rows)
    output_tokens = sum(r.output_tokens for r in rows)
    cache_read_tokens = sum(r.cache_read_tokens for r in rows)
    cost_usd = sum(r.cost_usd for r in rows if r.cost_usd is not None)
    turns = len(rows)
    estimated_turns = sum(1 for r in rows if r.estimated)
    last_active = rows[0].created_at if rows else None

    _, by_model, by_bot, by_source = _breakdowns(rows, bots, total_tokens)
    member = {
        "user_id": user.id if user else None,
        "display_name": user.display_name if user else "系统 / 未归属",
        "email": user.email if user else "",
        "is_admin": user.is_admin if user else False,
        "total_tokens": total_tokens,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cost_usd": round(cost_usd, 6),
        "turns": turns,
        "estimated_turns": estimated_turns,
        "avg_tokens_per_turn": round(total_tokens / turns) if turns else 0,
        "share": 1.0 if total_tokens > 0 else 0.0,
        "top_bot": by_bot[0]["bot_name"] if by_bot else None,
        "top_harness": by_model[0]["harness_label"] if by_model else None,
        "last_active_at": last_active,
    }
    recent = [
        {
            "id": r.id,
            "created_at": r.created_at,
            "source": r.source,
            "source_label": source_label(r.source),
            "bot_id": r.bot_id,
            "bot_name": bots[r.bot_id].name
            if r.bot_id in bots
            else ("已删除 Bot" if r.bot_id is not None else "系统后台"),
            "harness": r.harness,
            "harness_label": harness_label(r.harness),
            "model": r.model or "默认模型",
            "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens,
            "cache_read_tokens": r.cache_read_tokens,
            "total_tokens": r.total_tokens,
            "context_tokens": r.context_tokens,
            "context_window": r.context_window,
            "estimated": r.estimated,
            "cost_usd": round(r.cost_usd, 6) if r.cost_usd is not None else None,
            "duration_ms": r.duration_ms,
            "status": r.status,
            "project_name": projects.get(r.project_id) if r.project_id else None,
        }
        for r in rows[:limit]
    ]
    return {
        "range": {"days": days, "tz": tz_name, "start_at": start_utc, "end_at": now_utc},
        "member": member,
        "daily": _daily_series(list(reversed(rows)), zone, cal_days, now_utc),
        "by_bot": by_bot,
        "by_model": by_model,
        "by_source": by_source,
        "recent": recent,
    }
