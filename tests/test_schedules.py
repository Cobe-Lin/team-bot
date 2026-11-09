"""Scheduled tasks and bot email."""

import json

import pytest
from helpers import (
    last_reply,
    make_bot,
    messages,
    open_dm,
    pending_card,
    send,
    settle,
    use_fake_tool_bot,
)

from team_bot.harness.oneshot import tool_runtime
from team_bot.models import AuditLog, Bot
from team_bot.schedules import routes as schedule_routes
from team_bot.schedules.service import ParseError, extract_json


def create(client, headers, **kw):
    body = {"cron": "0 9 * * 1-5", "timezone": "Asia/Shanghai", "instruction": "汇报进度", **kw}
    return client.post("/api/schedules", json=body, headers=headers)


def test_schedule_crud_syncs_jobs(client, alice, bob, fake):
    bot = make_bot(client, alice)
    resp = create(client, alice, bot_id=bot["id"], description="工作日早上九点汇报进度")
    assert resp.status_code == 201, resp.text
    schedule = resp.json()
    assert schedule["chat_kind"] == "dm" and schedule["chat_title"] == "Coder"
    assert schedule["next_run_at"] is not None
    scheduler = client.app.state.scheduler
    assert scheduler.job_ids() == [f"schedule:{schedule['id']}"]

    # The DM is the same one the user would open by hand.
    assert open_dm(client, alice, bot["id"])["id"] == schedule["chat_id"]

    assert client.get("/api/schedules", headers=bob).json() == []
    assert (
        client.patch(
            f"/api/schedules/{schedule['id']}", json={"enabled": False}, headers=bob
        ).status_code
        == 404
    )

    off = client.patch(
        f"/api/schedules/{schedule['id']}", json={"enabled": False}, headers=alice
    ).json()
    assert off["enabled"] is False and off["next_run_at"] is None
    assert scheduler.job_ids() == []

    on = client.patch(
        f"/api/schedules/{schedule['id']}",
        json={"enabled": True, "cron": "30 18 * * *"},
        headers=alice,
    ).json()
    assert on["cron"] == "30 18 * * *"
    assert scheduler.job_ids() == [f"schedule:{schedule['id']}"]

    assert client.delete(f"/api/schedules/{schedule['id']}", headers=alice).status_code == 204
    assert client.get("/api/schedules", headers=alice).json() == []
    assert scheduler.job_ids() == []


def test_invalid_cron_and_targets_are_rejected(client, alice, bob, fake):
    bot = make_bot(client, alice)
    for cron, zone in (("every day", "UTC"), ("0 9 * * *", "Mars/Base"), ("61 9 * * *", "UTC")):
        resp = create(client, alice, bot_id=bot["id"], cron=cron, timezone=zone)
        assert resp.status_code == 422 and resp.json()["detail"] == "invalid_cron"

    # Bob cannot use Alice's private bot.
    assert create(client, bob, bot_id=bot["id"]).status_code == 404

    project = client.post("/api/projects", json={"name": "lab"}, headers=alice).json()
    group = client.post(
        "/api/chats", json={"kind": "group", "project_id": project["id"]}, headers=alice
    ).json()
    resp = create(client, alice, bot_id=bot["id"], chat_id=group["id"])
    assert resp.json()["detail"] == "bot_not_in_chat"
    assert create(client, bob, bot_id=bot["id"], chat_id=group["id"]).status_code == 404


def test_run_now_prompts_the_bot_in_a_group(client, alice, fake):
    bot = make_bot(client, alice)
    project = client.post("/api/projects", json={"name": "lab"}, headers=alice).json()
    group = client.post(
        "/api/chats",
        json={"kind": "group", "project_id": project["id"], "bot_ids": [bot["id"]]},
        headers=alice,
    ).json()
    schedule = create(
        client, alice, bot_id=bot["id"], chat_id=group["id"], instruction="整理今日提交"
    ).json()
    assert schedule["project_id"] == project["id"] and schedule["chat_kind"] == "group"

    ran = client.post(f"/api/schedules/{schedule['id']}/run", headers=alice).json()
    assert ran["last_status"] == "ok" and ran["last_run_at"]
    settle(client)
    msgs = messages(client, alice, group["id"])
    trigger = next(m for m in msgs if m["meta"].get("schedule_id") == schedule["id"])
    assert trigger["sender_name"] == "系统" and trigger["content"] == "[定时任务] 整理今日提交"
    assert "整理今日提交" in last_reply(client, alice, group["id"])["content"]


def test_scheduler_restores_jobs_on_start(client, alice, fake):
    bot = make_bot(client, alice)
    keep = create(client, alice, bot_id=bot["id"]).json()
    create(client, alice, bot_id=bot["id"], enabled=False)
    scheduler = client.app.state.scheduler
    scheduler.shutdown()
    assert scheduler.job_ids() == []
    client.portal.call(_start, scheduler)
    assert scheduler.job_ids() == [f"schedule:{keep['id']}"]


async def _start(scheduler):
    scheduler.start()


def test_parse_uses_the_tool_model(client, alice, monkeypatch):
    async def fake_parse(state, text, timezone):
        assert text == "每天早上 9 点提醒我站会" and timezone == "Asia/Shanghai"
        return {"cron": "0 9 * * *", "timezone": timezone, "instruction": "提醒站会"}

    monkeypatch.setattr(schedule_routes, "parse_description", fake_parse)
    resp = client.post(
        "/api/schedules/parse",
        json={"text": "每天早上 9 点提醒我站会", "timezone": "Asia/Shanghai"},
        headers=alice,
    )
    assert resp.status_code == 200
    assert resp.json()["cron"] == "0 9 * * *" and resp.json()["next_run_at"]

    async def failing(state, text, timezone):
        raise ParseError("nope")

    monkeypatch.setattr(schedule_routes, "parse_description", failing)
    resp = client.post("/api/schedules/parse", json={"text": "随便"}, headers=alice)
    assert resp.status_code == 422 and resp.json()["detail"] == "schedule_parse_failed"


def test_parse_runs_on_the_tool_bot(client, alice, fake):
    """Parsing uses the 后台助手's harness, model, effort and account."""
    use_fake_tool_bot(client, alice, model="m-bg", effort="low")
    resp = client.post("/api/schedules/parse", json={"text": "hello"}, headers=alice)
    # The fake driver echoes instead of answering JSON.
    assert resp.status_code == 422
    assert (fake.calls[-1].model, fake.calls[-1].effort) == ("m-bg", "low")

    acc = client.post(
        "/api/accounts",
        json={"harness": "claude", "name": "后台", "kind": "api_key", "secret": "sk-bg"},
        headers=alice,
    ).json()
    state = client.app.state
    with state.session_factory() as session:
        bot = session.query(Bot).filter_by(system_kind="tool").one()
        bot.harness, bot.account_id = "claude", acc["id"]
        session.commit()
        assert (
            tool_runtime(session, state.cipher, state.settings.home).env["ANTHROPIC_API_KEY"]
            == "sk-bg"
        )


def test_extract_json_skips_prose():
    assert extract_json('好的：\n```json\n{"cron": "0 9 * * *"}\n```') == {"cron": "0 9 * * *"}
    assert extract_json('{bad} then {"a": {"b": 1}}') == {"a": {"b": 1}}
    with pytest.raises(ParseError):
        extract_json("no json here")


def test_send_email_needs_approval_and_is_audited(client, alice, fake, mailer, inproc_mcp):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    args = '{"to": ["ops@example.com"], "subject": "日报", "body": "今天一切正常"}'
    client.post(
        f"/api/chats/{chat['id']}/messages",
        json={"content": f"!mcp send_email {args}"},
        headers=alice,
    )
    card = pending_card(client, alice, chat["id"])
    assert card["meta"]["categories"][0]["id"] == "send_email"
    assert "ops@example.com" in card["meta"]["summary"]
    assert mailer.sent == []
    client.post(
        f"/api/approvals/{card['meta']['approval_id']}", json={"approve": True}, headers=alice
    )
    settle(client)
    assert "已发送邮件" in last_reply(client, alice, chat["id"])["content"]
    sent = mailer.sent[-1]
    assert (sent.to, sent.subject, sent.sender_name) == ("ops@example.com", "日报", "Coder")

    with client.app.state.session_factory() as session:
        entry = session.query(AuditLog).filter_by(action="email.sent").one()
        assert entry.detail == {"to": ["ops@example.com"], "subject": "日报"}

    client.post(
        f"/api/chats/{chat['id']}/messages",
        json={"content": '!mcp send_email {"to": ["not-an-address"], "subject": "x"}'},
        headers=alice,
    )
    settle(client)
    assert "收件人地址无效" in last_reply(client, alice, chat["id"])["content"]


def mcp(client, headers, chat_id, tool, args):
    """Has the fake bot call a team-bot MCP tool and returns its reply."""
    payload = json.dumps(args, ensure_ascii=False)
    send(client, headers, chat_id, f"!mcp {tool} {payload}")
    settle(client)
    return last_reply(client, headers, chat_id)["content"]


def test_bot_schedules_itself_from_chat(client, alice, bob, fake, inproc_mcp):
    bot = make_bot(client, alice, visibility="public")
    chat = open_dm(client, alice, bot["id"])
    args = {
        "cron": "0 9 * * 1-5",
        "instruction": "汇总昨天的提交",
        "description": "工作日 9 点汇总",
    }
    assert "已创建定时任务" in mcp(client, alice, chat["id"], "create_schedule", args)
    notice = [m for m in messages(client, alice, chat["id"]) if m["kind"] == "system"][-1]
    assert "Alice 给 Coder 安排了定时任务「工作日 9 点汇总」" in notice["content"]

    (listed,) = client.get(f"/api/bots/{bot['id']}/schedules", headers=alice).json()
    assert (listed["owner_name"], listed["can_manage"], listed["chat_kind"]) == (
        "Alice",
        True,
        "dm",
    )
    assert (listed["timezone"], listed["chat_id"]) == ("Asia/Shanghai", chat["id"])
    assert client.app.state.scheduler.job_ids() == [f"schedule:{listed['id']}"]
    # Bob can see the public bot but is not in Alice's DM.
    assert client.get(f"/api/bots/{bot['id']}/schedules", headers=bob).json() == []

    bad = mcp(client, alice, chat["id"], "create_schedule", {**args, "cron": "daily"})
    assert "cron 或时区无效" in bad
    assert f"id={listed['id']}" in mcp(client, alice, chat["id"], "list_schedules", {})
    reply = mcp(client, alice, chat["id"], "cancel_schedule", {"schedule_id": listed["id"]})
    assert "已取消" in reply
    assert client.get(f"/api/bots/{bot['id']}/schedules", headers=alice).json() == []
    assert client.app.state.scheduler.job_ids() == []


def test_bot_schedules_hidden_for_private_bots(client, alice, bob, fake):
    bot = make_bot(client, bob)
    assert client.get(f"/api/bots/{bot['id']}/schedules", headers=alice).status_code == 404
    create(client, bob, bot_id=bot["id"])
    (s,) = client.get(f"/api/bots/{bot['id']}/schedules", headers=bob).json()
    assert s["owner_name"] == "Bob" and s["can_manage"] is True


@pytest.mark.parametrize(
    ("cron", "expected"),
    [
        ("0 12 * * 1", "2026-11-09 12:00 Monday"),
        ("0 18 * * 5", "2026-11-13 18:00 Friday"),
        ("0 9 * * 0", "2026-11-15 09:00 Sunday"),
        ("0 9 * * 7", "2026-11-15 09:00 Sunday"),
        ("30 8 * * 1-5", "2026-11-09 08:30 Monday"),
        ("0 10 * * 6,0", "2026-11-14 10:00 Saturday"),
        ("0 10 * * sat-sun", "2026-11-14 10:00 Saturday"),
    ],
)
def test_cron_weekdays_count_from_sunday(cron, expected):
    """Standard cron numbers weekdays from Sunday; APScheduler from Monday."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from team_bot.schedules.service import make_trigger

    zone = ZoneInfo("Asia/Shanghai")
    sunday = datetime(2026, 11, 8, 13, 0, tzinfo=zone)
    fire = make_trigger(cron, "Asia/Shanghai").get_next_fire_time(None, sunday)
    assert f"{fire.astimezone(zone):%Y-%m-%d %H:%M %A}" == expected


def test_cron_weekday_field_rejects_garbage():
    from team_bot.schedules.service import cron_weekdays

    assert cron_weekdays("*") == "*"
    assert cron_weekdays("*/2") == "sun,tue,thu,sat"
    assert cron_weekdays("5-1") == "sun,mon,fri,sat"
    for bad in ("8", "mon-", "x", "1/0"):
        with pytest.raises(ValueError):
            cron_weekdays(bad)
