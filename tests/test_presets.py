"""Preset system bots and their draft cards."""

import json

from helpers import last_reply, messages, open_dm, settle

from team_bot.bots.presets import seed_system_bots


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


def test_system_bots_are_seeded_once_and_read_only(client, alice):
    creator = system_bot(client, alice, "bot_creator")
    assert creator["name"] == "Bot 创建员" and "draft_bot" in creator["description"]
    with client.app.state.session_factory() as session:
        seed_system_bots(session)
    kinds = [b["system_kind"] for b in client.get("/api/bots", headers=alice).json()]
    assert sorted(k for k in kinds if k) == ["bot_creator", "spec_writer"]
    resp = client.patch(f"/api/bots/{creator['id']}", json={"name": "x"}, headers=alice)
    assert resp.status_code in (403, 404)


def test_bot_creator_drafts_then_creates_on_confirm(client, alice, bob, fake, inproc_mcp):
    use_fake_tool_harness(client, alice, model="tool-model")
    creator = system_bot(client, bob, "bot_creator")
    chat = open_dm(client, bob, creator["id"])
    spec = client.post(
        "/api/specs", json={"title": "S", "category": "c", "content": "x"}, headers=alice
    ).json()  # Alice's private spec: Bob may not mount it.
    args = {
        "name": "Reviewer",
        "description": "审查代码",
        "harness": "fake",
        "spec_ids": [spec["id"]],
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
    assert bot["specs"] == [] and bot["visibility"] == "private"
    again = client.post(f"/api/drafts/{card['id']}/confirm", json={}, headers=bob)
    assert again.status_code == 409


def test_draft_bot_rejects_unknown_harness(client, alice, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    chat = open_dm(client, alice, system_bot(client, alice, "bot_creator")["id"])
    reply = call(client, alice, chat["id"], "draft_bot", {"name": "x", "harness": "nope"})
    assert "不支持的 harness" in reply
    assert drafts(client, alice, chat["id"]) == []


def test_spec_writer_creates_updates_and_discards(client, alice, bob, fake, inproc_mcp):
    use_fake_tool_harness(client, alice)
    writer = system_bot(client, alice, "spec_writer")
    chat = open_dm(client, alice, writer["id"])
    listing = call(client, alice, chat["id"], "list_specs", {})
    assert "[编码]" in listing or "id=" in listing

    new = {"title": "提交规范", "category": "编码", "content": "# 规则\n- 小步提交"}
    call(client, alice, chat["id"], "draft_spec", new)
    card = drafts(client, alice, chat["id"])[-1]
    resp = client.post(
        f"/api/drafts/{card['id']}/confirm", json={"visibility": "public"}, headers=alice
    )
    spec_id = resp.json()["meta"]["result_id"]
    spec = client.get(f"/api/specs/{spec_id}", headers=alice).json()
    assert (spec["title"], spec["visibility"]) == ("提交规范", "public")
    assert f"id={spec_id}" in call(client, alice, chat["id"], "list_specs", {})

    call(client, alice, chat["id"], "draft_spec", {**new, "content": "v2", "spec_id": spec_id})
    card = drafts(client, alice, chat["id"])[-1]
    assert card["meta"]["spec_id"] == spec_id
    client.post(f"/api/drafts/{card['id']}/confirm", json={}, headers=alice)
    assert client.get(f"/api/specs/{spec_id}", headers=alice).json()["content"] == "v2"

    preset = next(s for s in client.get("/api/specs", headers=alice).json() if s["is_preset"])
    reply = call(client, alice, chat["id"], "draft_spec", {**new, "spec_id": preset["id"]})
    assert "只能修改发起人自己的规范" in reply

    call(client, alice, chat["id"], "draft_spec", new)
    card = drafts(client, alice, chat["id"])[-1]
    resp = client.post(f"/api/drafts/{card['id']}/discard", headers=alice)
    assert resp.json()["meta"]["status"] == "discarded"
    titles = [s["title"] for s in client.get("/api/specs", headers=alice).json()]
    assert titles.count("提交规范") == 1
