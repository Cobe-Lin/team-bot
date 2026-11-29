"""Admin-only AI token usage tracking, aggregation, backfill and CSV export."""

import sqlite3
from datetime import timedelta

from helpers import make_bot, open_dm, send, settle

from team_bot.db import utcnow
from team_bot.migrate import upgrade
from team_bot.models import TokenUsageRecord, User
from team_bot.usage.service import record_usage


def _uid(client, email: str) -> int:
    with client.app.state.session_factory() as s:
        return s.query(User).filter_by(email=email).one().id


def test_usage_endpoints_require_admin(client, alice, bob):
    """Only admins can query summary, member detail or CSV export."""
    for path in (
        "/api/admin/usage/summary",
        "/api/admin/usage/members/1",
        "/api/admin/usage/export.csv",
    ):
        assert client.get(path).status_code == 401
        resp = client.get(path, headers=bob)
        assert resp.status_code == 403 and resp.json()["detail"] == "admin_required"
        assert client.get(path, headers=alice).status_code == 200


def test_dm_group_and_compact_usage_attribution(client, alice, bob, fake):
    """Chat turns record exact tokens, context fallbacks and member attribution."""
    alice_id = _uid(client, "alice@x.com")
    bob_id = _uid(client, "bob@x.com")

    bot = make_bot(
        client,
        alice,
        name="Coder",
        model="fake-large",
        visibility="public",
        allow_reference=True,
    )
    # 1) Alice DM with exact input/output + cost
    dm = open_dm(client, alice, bot["id"])
    send(client, alice, dm["id"], "!usage 2000 8000 1500 500 0.024\nhello")
    settle(client)

    # 2) Group chat where Bob wakes the bot with context-only usage (estimated)
    proj = client.post("/api/projects", json={"name": "app", "dir": "app"}, headers=alice).json()
    grp = client.post(
        "/api/chats",
        json={
            "kind": "group",
            "title": "研发群",
            "project_id": proj["id"],
            "bot_ids": [bot["id"]],
            "user_ids": [bob_id],
        },
        headers=alice,
    ).json()
    send(client, bob, grp["id"], "@Coder check this\n!usage 600 4000")
    settle(client)

    # 3) Alice compacts DM context
    resp = client.post(f"/api/chats/{dm['id']}/compact", json={}, headers=alice)
    assert resp.status_code == 202, resp.text
    settle(client)

    summary = client.get("/api/admin/usage/summary?days=30", headers=alice).json()
    totals = summary["totals"]
    assert totals["turns"] == 3
    assert totals["input_tokens"] == 1500
    assert totals["output_tokens"] == 500
    assert totals["total_tokens"] == 2600  # 2000 exact + 600 estimated + 0 compact
    assert totals["estimated_turns"] == 1
    assert totals["unreported_turns"] == 1
    assert totals["cost_recorded_turns"] == 1
    assert abs(totals["cost_usd"] - 0.024) < 1e-6
    assert totals["active_users"] == 2
    assert totals["total_users"] == 2
    assert totals["active_bots"] == 1

    # Member ranking: Alice first (2000), Bob second (600)
    members = summary["members"]
    assert [m["user_id"] for m in members] == [alice_id, bob_id]
    assert members[0]["total_tokens"] == 2000
    assert members[0]["turns"] == 2
    assert members[0]["top_bot"] == "Coder"
    assert members[1]["total_tokens"] == 600
    assert members[1]["estimated_turns"] == 1
    assert members[1]["turns"] == 1

    # Breakdowns
    sources = {s["key"]: s for s in summary["by_source"]}
    assert sources["dm"]["total_tokens"] == 2000
    assert sources["group"]["total_tokens"] == 600
    assert sources["compact"]["turns"] == 1

    # Source filter
    only_group = client.get("/api/admin/usage/summary?days=30&source=group", headers=alice).json()
    assert only_group["totals"]["turns"] == 1
    assert only_group["totals"]["total_tokens"] == 600

    # Member drill-down exposes metadata only (never private message text)
    detail = client.get(f"/api/admin/usage/members/{bob_id}?days=30", headers=alice).json()
    assert detail["member"]["display_name"] == "Bob"
    assert len(detail["recent"]) == 1
    rec = detail["recent"][0]
    assert rec["source"] == "group"
    assert rec["estimated"] is True
    assert rec["project_name"] == "app"
    assert "content" not in rec

    assert client.get("/api/admin/usage/members/99999", headers=alice).status_code == 404


def test_period_comparison_and_csv_export(client, alice, bob):
    """Window comparison contrasts current vs previous period; CSV includes BOM."""
    alice_id = _uid(client, "alice@x.com")
    bob_id = _uid(client, "bob@x.com")
    now = utcnow()

    with client.app.state.session_factory() as s:
        # Current 7-day window
        record_usage(
            s,
            user_id=alice_id,
            source="dm",
            harness="claude",
            model="claude-sonnet-5-5",
            usage={
                "input_tokens": 3000,
                "output_tokens": 1000,
                "cache_read_tokens": 500,
                "cost_usd": 0.05,
            },
            duration_ms=2500,
            created_at=now - timedelta(hours=2),
        )
        # Previous 7-day window (10 days ago)
        record_usage(
            s,
            user_id=bob_id,
            source="group",
            harness="codex",
            model="gpt-5",
            usage={"input_tokens": 1500, "output_tokens": 500, "cost_usd": 0.02},
            duration_ms=1800,
            created_at=now - timedelta(days=10),
        )
        s.commit()

    week = client.get("/api/admin/usage/summary?days=7", headers=alice).json()
    assert week["totals"]["total_tokens"] == 4000
    assert week["totals"]["cache_read_tokens"] == 500
    assert week["previous"]["total_tokens"] == 2000
    assert week["previous"]["turns"] == 1
    assert len(week["daily"]) == 7

    all_time = client.get("/api/admin/usage/summary?days=0", headers=alice).json()
    assert all_time["totals"]["total_tokens"] == 6000
    assert all_time["previous"] is None

    csv_resp = client.get("/api/admin/usage/export.csv?days=30", headers=alice)
    assert csv_resp.status_code == 200
    assert csv_resp.headers["content-type"].startswith("text/csv")
    assert "team-bot-token-usage-30d.csv" in csv_resp.headers["content-disposition"]
    raw = csv_resp.content.decode("utf-8")
    assert raw.startswith("\ufeff成员,邮箱,角色,总 Token")
    assert "Alice,alice@x.com,管理员,4000,3000,1000,500,1" in raw
    assert "Bob,bob@x.com,成员,2000,1500,500,0,1" in raw


def test_migration_0025_backfills_historical_messages(tmp_path):
    """Upgrading from 0024 backfills token usage from existing bot replies."""
    db = tmp_path / "hist.db"
    url = f"sqlite:///{db}"
    upgrade(url, "0024")
    t1 = "2026-11-20 10:00:00"
    t2 = "2026-11-20 10:00:05"
    with sqlite3.connect(db) as c:
        c.execute(
            "insert into users (id, email, display_name, password_hash, is_admin, token_version,"
            " created_at) values (1, 'a@x.com', 'Alice', 'h', 1, 0, ?)",
            (t1,),
        )
        c.execute(
            "insert into bots (id, owner_id, name, description, harness, model, visibility,"
            " allow_reference, allow_edit, danger_config, env_groups, avatar_version, created_at,"
            " updated_at) values (5, 1, 'Helper', '', 'claude', 'claude-sonnet-5-5', 'private',"
            " 0, 0, '{}', '[]', 0, ?, ?)",
            (t1, t1),
        )
        c.execute(
            "insert into chats (id, kind, title, memory_cursor, created_at, updated_at)"
            " values (10, 'dm', '', 0, ?, ?)",
            (t1, t1),
        )
        c.execute(
            "insert into chat_members (chat_id, user_id, repo_ids, env_var_ids, env_groups,"
            " worktree, context_start, last_seen_message_id, pending_ids, created_at)"
            " values (10, 1, '[]', '[]', '[]', 0, 0, 0, '[]', ?)",
            (t1,),
        )
        c.execute(
            "insert into messages (id, chat_id, bot_id, kind, content, meta, status, created_at,"
            " updated_at) values (100, 10, 5, 'text', 'reply',"
            ' \'{"usage": {"input_tokens": 800, "output_tokens": 200, "cost_usd": 0.01},'
            ' "started_at": "2026-11-20T10:00:00+00:00",'
            ' "finished_at": "2026-11-20T10:00:05+00:00"}\', \'done\', ?, ?)',
            (t2, t2),
        )
    upgrade(url)
    with sqlite3.connect(db) as c:
        rows = c.execute(
            "select user_id, bot_id, source, harness, model, input_tokens, output_tokens,"
            " total_tokens, estimated, duration_ms from token_usage_records"
        ).fetchall()
    assert rows == [(1, 5, "dm", "claude", "claude-sonnet-5-5", 800, 200, 1000, 0, 5000)]


def test_record_usage_is_idempotent_by_message_id(client, alice, fake):
    """Recording twice for the same message_id updates instead of duplicating."""
    alice_id = _uid(client, "alice@x.com")
    bot = make_bot(client, alice)
    dm = open_dm(client, alice, bot["id"])
    with client.app.state.session_factory() as s:
        from team_bot.models import Message

        msg = Message(chat_id=dm["id"], bot_id=bot["id"], kind="text", content="ok")
        s.add(msg)
        s.flush()
        record_usage(s, user_id=alice_id, message_id=msg.id, usage={"input_tokens": 100})
        record_usage(
            s, user_id=alice_id, message_id=msg.id, usage={"input_tokens": 100, "output_tokens": 50}
        )
        s.commit()
        rows = s.query(TokenUsageRecord).filter_by(message_id=msg.id).all()
        assert len(rows) == 1
        assert rows[0].total_tokens == 150
