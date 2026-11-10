"""Preset system bots and their draft cards."""

import json

from helpers import (
    last_reply,
    make_bot,
    messages,
    open_dm,
    paste_skill,
    settle,
    tool_bot,
    use_fake_tool_bot,
)

from team_bot.bots.presets import persona_digest, seed_system_bots
from team_bot.models import Bot


def system_bot(client, headers, kind):
    bots = client.get("/api/bots?scope=market", headers=headers).json()
    return next(b for b in bots if b["system_kind"] == kind)


def use_fake_tool_harness(client, headers, model=None):
    """Points the Bot creator at the fake harness; ``headers`` must be an admin."""
    creator = system_bot(client, headers, "bot_creator")
    body = {"harness": "fake", "model": model or ""}
    resp = client.patch(f"/api/bots/{creator['id']}", json=body, headers=headers)
    assert resp.status_code == 200, resp.text


def call(client, headers, chat_id, tool, args):
    client.post(
        f"/api/chats/{chat_id}/messages",
        json={"content": f"!mcp {tool} {json.dumps(args, ensure_ascii=False)}"},
        headers=headers,
    )
    settle(client)
    return last_reply(client, headers, chat_id)["content"]


def drafts(client, headers, chat_id):
    return [m for m in messages(client, headers, chat_id) if m["kind"] == "draft"]


def test_system_bots_are_seeded_once_and_admin_only(client, alice, bob):
    creator = system_bot(client, alice, "bot_creator")
    assert creator["name"] == "Bot 创建员" and "draft_bot" in creator["description"]
    assert "默认用中文回复" in creator["description"]
    with client.app.state.session_factory() as session:
        seed_system_bots(session)
    kinds = [b["system_kind"] for b in client.get("/api/bots", headers=alice).json()]
    assert sorted(k for k in kinds if k) == ["bot_creator", "skill_bot", "tool"]
    resp = client.patch(f"/api/bots/{creator['id']}", json={"name": "x"}, headers=bob)
    assert resp.status_code == 403


def test_tool_bot_is_admin_only_and_never_chats(client, alice, bob, fake):
    """The 后台助手 only carries a runtime: no chats, market, persona or forks."""
    bot = tool_bot(client, alice)
    assert bot["name"] == "后台助手" and bot["can_use"] is False
    # The admin finds it on the Bot page (market tab) but can't add it to chats.
    for scope in ("all", "market"):
        listed = client.get(f"/api/bots?scope={scope}", headers=alice).json()
        assert bot["id"] in [b["id"] for b in listed]
    listed = client.get("/api/bots?scope=usable", headers=alice).json()
    assert bot["id"] not in [b["id"] for b in listed]
    for scope in ("all", "market", "usable"):
        listed = client.get(f"/api/bots?scope={scope}", headers=bob).json()
        assert bot["id"] not in [b["id"] for b in listed]
    assert client.get(f"/api/bots/{bot['id']}", headers=bob).status_code == 404
    resp = client.post("/api/chats", json={"bot_id": bot["id"]}, headers=alice)
    assert resp.status_code in (403, 404, 422)
    assert client.post(f"/api/bots/{bot['id']}/fork", headers=alice).status_code == 422
    url = f"/api/bots/{bot['id']}"
    resp = client.patch(url, json={"description": "聊天吧"}, headers=alice)
    assert resp.status_code == 422 and "system_bot_readonly" in resp.text
    resp = client.patch(
        url, json={"harness": "fake", "model": "m", "effort": "high"}, headers=alice
    )
    assert resp.status_code == 200, resp.text


def test_tool_bot_starts_from_the_old_tool_settings(client):
    """A new install of the 后台助手 carries over the 工具 Bot settings once."""
    factory = client.app.state.session_factory
    with factory() as session:
        session.query(Bot).filter_by(system_kind="tool").delete()
        session.commit()
        seed_system_bots(session, {"tool": {"harness": "codex", "model": "gpt-x"}})
        bot = session.query(Bot).filter_by(system_kind="tool").one()
        assert (bot.harness, bot.model, bot.visibility) == ("codex", "gpt-x", "private")
        bot.model = "changed"
        session.commit()
        seed_system_bots(session, {"tool": {"harness": "claude", "model": "other"}})
        assert session.query(Bot).filter_by(system_kind="tool").one().model == "changed"


def test_system_bot_has_its_own_runtime(client, alice, fake):
    """Admins pick a system bot's harness and model; secrets stay off limits."""
    creator = system_bot(client, alice, "bot_creator")
    url = f"/api/bots/{creator['id']}"
    body = {"harness": "fake", "model": "m1", "effort": "high"}
    resp = client.patch(url, json=body, headers=alice)
    assert resp.status_code == 200, resp.text
    bot = resp.json()
    assert (bot["harness"], bot["model"], bot["effort"]) == ("fake", "m1", "high")
    assert client.patch(url, json={"harness": "nope"}, headers=alice).status_code == 422
    resp = client.patch(url, json={"api_key": "k"}, headers=alice)
    assert resp.status_code == 422 and "system_bot_readonly" in resp.text

    use_fake_tool_bot(client, alice, model="tool-model")
    chat = open_dm(client, alice, creator["id"])
    client.post(f"/api/chats/{chat['id']}/messages", json={"content": "hi"}, headers=alice)
    settle(client)
    assert (fake.calls[-1].model, fake.calls[-1].effort) == ("m1", "high")


def test_unedited_system_bot_personas_follow_the_shipped_preset(client):
    """Old installs pick up persona changes; admin edits survive restarts."""
    factory = client.app.state.session_factory

    def creator(session):
        return session.query(Bot).filter_by(system_kind="bot_creator").one()

    with factory() as session:
        bot = creator(session)
        bot.description = "调用 list_specs 查看规范"
        bot.preset_digest = persona_digest(bot.description)
        session.commit()
        seed_system_bots(session)
        assert "list_extensions" in creator(session).description

        creator(session).description = "管理员改过的人设"
        session.commit()
        seed_system_bots(session)
        assert creator(session).description == "管理员改过的人设"


def test_bot_creator_drafts_then_creates_on_confirm(client, alice, bob, fake, inproc_mcp):
    use_fake_tool_harness(client, alice, model="tool-model")
    creator = system_bot(client, bob, "bot_creator")
    chat = open_dm(client, bob, creator["id"])
    skill = paste_skill(client, alice)  # Alice's private skill: Bob may not mount it.
    args = {
        "name": "Reviewer",
        "description": "审查代码",
        "harness": "fake",
        "extension_ids": [skill["id"]],
    }
    assert "已生成草稿卡片" in call(client, bob, chat["id"], "draft_bot", args)
    assert fake.calls[-1].model == "tool-model"

    (card,) = drafts(client, bob, chat["id"])
    assert card["meta"]["draft_type"] == "bot" and card["meta"]["status"] == "pending"
    assert card["sender_name"] == "Bot 创建员"
    assert (
        client.post(f"/api/drafts/{card['id']}/confirm", json={}, headers=alice).status_code == 404
    )

    resp = client.post(
        f"/api/drafts/{card['id']}/confirm",
        json={"data": {"name": "Reviewer 2"}},
        headers=bob,
    )
    assert resp.status_code == 200, resp.text
    meta = resp.json()["meta"]
    assert (meta["status"], meta["decided_by"]) == ("confirmed", "Bob")
    bot = client.get(f"/api/bots/{meta['result_id']}", headers=bob).json()
    assert (bot["name"], bot["harness"], bot["is_owner"]) == ("Reviewer 2", "fake", True)
    assert bot["extensions"] == [] and bot["visibility"] == "private"
    again = client.post(f"/api/drafts/{card['id']}/confirm", json={}, headers=bob)
    assert again.status_code == 409


def test_draft_bot_carries_schedules_created_on_confirm(client, alice, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    chat = open_dm(client, alice, system_bot(client, alice, "bot_creator")["id"])
    friday = {"description": "每周五 18:00 提醒填周报", "cron": "0 18 * * 5", "instruction": "提醒"}
    monday = {"cron": "0 12 * * 1", "instruction": "汇总周报", "timezone": "UTC"}
    args = {"name": "周报管理员", "harness": "fake", "schedules": [friday, monday]}
    assert "已生成草稿卡片" in call(client, alice, chat["id"], "draft_bot", args)
    (card,) = drafts(client, alice, chat["id"])
    assert [s["cron"] for s in card["meta"]["data"]["schedules"]] == ["0 18 * * 5", "0 12 * * 1"]

    # The human dropped the Monday task on the card before confirming.
    data = {"schedules": [friday]}
    resp = client.post(f"/api/drafts/{card['id']}/confirm", json={"data": data}, headers=alice)
    assert resp.status_code == 200, resp.text
    meta = resp.json()["meta"]
    assert len(meta["schedule_ids"]) == 1
    (task,) = client.get(f"/api/bots/{meta['result_id']}/schedules", headers=alice).json()
    assert (task["cron"], task["timezone"]) == ("0 18 * * 5", "Asia/Shanghai")
    assert task["description"] == friday["description"]
    dm = open_dm(client, alice, meta["result_id"])
    assert task["chat_id"] == dm["id"]


def test_draft_bot_rejects_bad_schedule(client, alice, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    chat = open_dm(client, alice, system_bot(client, alice, "bot_creator")["id"])
    bad = {"name": "x", "schedules": [{"cron": "every friday", "instruction": "提醒"}]}
    assert "草稿字段无效" in call(client, alice, chat["id"], "draft_bot", bad)
    assert drafts(client, alice, chat["id"]) == []


def test_bad_schedule_edit_creates_nothing(client, alice, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    chat = open_dm(client, alice, system_bot(client, alice, "bot_creator")["id"])
    call(client, alice, chat["id"], "draft_bot", {"name": "Solo", "harness": "fake"})
    (card,) = drafts(client, alice, chat["id"])
    data = {"schedules": [{"cron": "61 * * * *", "instruction": "x"}]}
    resp = client.post(f"/api/drafts/{card['id']}/confirm", json={"data": data}, headers=alice)
    assert resp.json()["detail"] == "invalid_draft"
    names = [b["name"] for b in client.get("/api/bots?scope=mine", headers=alice).json()]
    assert "Solo" not in names


def test_draft_bot_rejects_unknown_harness(client, alice, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    chat = open_dm(client, alice, system_bot(client, alice, "bot_creator")["id"])
    reply = call(client, alice, chat["id"], "draft_bot", {"name": "x", "harness": "nope"})
    assert "不支持的 harness" in reply
    assert drafts(client, alice, chat["id"]) == []


def test_list_extensions_tool(client, alice, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    skill = paste_skill(client, alice, name="my-skill", description="做某事")
    chat = open_dm(client, alice, system_bot(client, alice, "bot_creator")["id"])
    listing = call(client, alice, chat["id"], "list_extensions", {})
    assert f"id={skill['id']}" in listing and "my-skill" in listing
    assert "skill-creator" in listing


def test_bot_creator_updates_an_existing_bot(client, alice, bob, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    mine = client.post(
        "/api/bots",
        json={"name": "Writer", "description": "写周报", "harness": "fake"},
        headers=bob,
    ).json()
    others = client.post("/api/bots", json={"name": "A", "harness": "fake"}, headers=alice).json()
    chat = open_dm(client, bob, system_bot(client, bob, "bot_creator")["id"])

    listing = call(client, bob, chat["id"], "list_my_bots", {})
    assert f"id={mine['id']} Writer" in listing and f"id={others['id']}" not in listing
    detail = call(client, bob, chat["id"], "get_bot", {"bot_id": mine["id"]})
    assert "写周报" in detail and "harness: fake" in detail
    denied = call(client, bob, chat["id"], "get_bot", {"bot_id": others["id"]})
    assert "没有找到" in denied

    args = {"bot_id": mine["id"], "name": "Writer", "description": "写周报，更简洁"}
    assert "已生成草稿卡片" in call(client, bob, chat["id"], "draft_bot", args)
    (card,) = drafts(client, bob, chat["id"])
    assert card["meta"]["data"]["target_name"] == "Writer"
    resp = client.post(f"/api/drafts/{card['id']}/confirm", json={}, headers=bob)
    assert resp.status_code == 200, resp.text
    assert resp.json()["meta"]["result_id"] == mine["id"]
    bot = client.get(f"/api/bots/{mine['id']}", headers=bob).json()
    assert (bot["description"], bot["harness"]) == ("写周报，更简洁", "fake")
    names = [b["name"] for b in client.get("/api/bots", headers=bob).json() if b["is_owner"]]
    assert names == ["Writer"]

    hijack = {"bot_id": others["id"], "name": "A", "description": "x"}
    assert "没有找到" in call(client, bob, chat["id"], "draft_bot", hijack)


def test_update_bot_changes_only_the_fields_given(client, alice, bob, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    mine = client.post(
        "/api/bots",
        json={"name": "Writer", "description": "写周报", "harness": "fake", "model": "m1"},
        headers=bob,
    ).json()
    others = client.post("/api/bots", json={"name": "A", "harness": "fake"}, headers=alice).json()
    chat = open_dm(client, bob, system_bot(client, bob, "bot_creator")["id"])

    assert "需要 bot_id" in call(client, bob, chat["id"], "update_bot", {"description": "x"})
    hijack = {"bot_id": others["id"], "description": "x"}
    assert "没有找到" in call(client, bob, chat["id"], "update_bot", hijack)
    assert drafts(client, bob, chat["id"]) == []

    args = {"bot_id": mine["id"], "description": "全程用中文写周报"}
    assert "已生成草稿卡片" in call(client, bob, chat["id"], "update_bot", args)
    (card,) = drafts(client, bob, chat["id"])
    data = card["meta"]["data"]
    assert (data["bot_id"], data["target_name"], data["name"]) == (mine["id"], "Writer", "Writer")
    resp = client.post(f"/api/drafts/{card['id']}/confirm", json={}, headers=bob)
    assert resp.status_code == 200, resp.text
    bot = client.get(f"/api/bots/{mine['id']}", headers=bob).json()
    assert (bot["name"], bot["description"]) == ("Writer", "全程用中文写周报")
    assert (bot["harness"], bot["model"]) == ("fake", "m1")
    names = [b["name"] for b in client.get("/api/bots", headers=bob).json() if b["is_owner"]]
    assert names == ["Writer"]


def test_tool_bot_ships_a_default_avatar(client, alice):
    """The 后台助手 shows its preset image until someone uploads another."""
    bot = tool_bot(client, alice)
    assert bot["avatar_url"].endswith("p")
    resp = client.get(bot["avatar_url"])
    assert resp.status_code == 200 and resp.content.startswith(b"\x89PNG")
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    files = {"file": ("a.png", png, "image/png")}
    resp = client.post(f"/api/bots/{bot['id']}/avatar", files=files, headers=alice)
    assert resp.status_code == 200 and not resp.json()["avatar_url"].endswith("p")
    assert client.get(resp.json()["avatar_url"]).content == png


def test_a_bot_drafts_changes_to_itself_for_its_owner(client, alice, bob, fake, inproc_mcp):
    bot = make_bot(
        client, alice, description="写代码的助手", visibility="public", allow_reference=True
    )
    mine = open_dm(client, alice, bot["id"])["id"]
    assert "写代码的助手" in call(client, alice, mine, "get_self", {})
    assert "优化自己" in fake.calls[-1].system_prompt

    new = "写代码的助手。回复尽量简短。"
    assert "已生成草稿卡片" in call(client, alice, mine, "update_self", {"description": new})
    (card,) = drafts(client, alice, mine)
    assert card["meta"]["data"]["bot_id"] == bot["id"]
    resp = client.post(f"/api/drafts/{card['id']}/confirm", json={}, headers=alice)
    assert resp.status_code == 200, resp.text
    updated = client.get(f"/api/bots/{bot['id']}", headers=alice).json()
    assert updated["description"] == new and updated["name"] == "Coder"

    # Someone using the shared bot is pointed at its owner instead.
    theirs = open_dm(client, bob, bot["id"])["id"]
    reply = call(client, bob, theirs, "update_self", {"description": "hijacked"})
    assert "所有者 Alice" in reply
    assert "所有者 Alice" in call(client, bob, theirs, "get_self", {})
    assert drafts(client, bob, theirs) == []
