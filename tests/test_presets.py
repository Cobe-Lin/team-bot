"""Preset system bots and their draft cards."""

import json

from helpers import last_reply, messages, open_dm, paste_skill, settle

from team_bot.bots.presets import persona_digest, seed_system_bots
from team_bot.models import Bot


def system_bot(client, headers, kind):
    bots = client.get("/api/bots?scope=market", headers=headers).json()
    return next(b for b in bots if b["system_kind"] == kind)


def use_fake_tool_harness(client, headers, model=None):
    body = {"tool_harness": "fake", "tool_model": model}
    assert client.put("/api/admin/settings", json=body, headers=headers).status_code == 200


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
    with client.app.state.session_factory() as session:
        seed_system_bots(session)
    kinds = [b["system_kind"] for b in client.get("/api/bots", headers=alice).json()]
    assert sorted(k for k in kinds if k) == ["bot_creator"]
    resp = client.patch(f"/api/bots/{creator['id']}", json={"name": "x"}, headers=bob)
    assert resp.status_code == 403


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
