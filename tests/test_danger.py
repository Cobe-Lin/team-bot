"""Permission broker, approval cards, bypass grants, secrets and audit."""

import json

from helpers import last_reply, make_bot, messages, open_dm, pending_card, send, settle


def test_dangerous_shell_waits_for_approval_and_bypass(client, alice, bob, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])

    send(client, alice, chat["id"], "!sh rm -rf build")
    card = pending_card(client, alice, chat["id"])
    meta = card["meta"]
    assert meta["categories"] == [{"id": "delete_files", "label": "删除文件"}]
    assert "rm -rf build" in card["content"]

    # Only people in the chat may answer.
    resp = client.post(f"/api/approvals/{meta['approval_id']}", json={"approve": True}, headers=bob)
    assert resp.status_code == 404
    resp = client.post(
        f"/api/approvals/{meta['approval_id']}",
        json={"approve": True, "bypass": "1h"},
        headers=alice,
    )
    assert resp.json()["status"] == "approved"
    settle(client)
    assert "[sh ok]" in last_reply(client, alice, chat["id"])["content"]
    again = client.post(
        f"/api/approvals/{meta['approval_id']}", json={"approve": False}, headers=alice
    )
    assert again.status_code == 409

    # The bypass covers the next delete without a card.
    send(client, alice, chat["id"], "!sh rm tmp.txt")
    settle(client)
    assert "[sh ok]" in last_reply(client, alice, chat["id"])["content"]
    cards = [m for m in messages(client, alice, chat["id"]) if m["kind"] == "approval"]
    assert len(cards) == 1 and cards[0]["meta"]["decided_by"] == "Alice"

    grants = client.get(f"/api/chats/{chat['id']}/bypass", headers=alice).json()
    assert [(g["category"], g["user_name"]) for g in grants] == [("delete_files", "Alice")]
    assert client.delete(f"/api/bypass/{grants[0]['id']}", headers=alice).status_code == 204
    assert client.get(f"/api/chats/{chat['id']}/bypass", headers=alice).json() == []

    send(client, alice, chat["id"], "!sh rm again.txt")
    card = pending_card(client, alice, chat["id"])
    client.post(
        f"/api/approvals/{card['meta']['approval_id']}", json={"approve": False}, headers=alice
    )
    settle(client)
    assert "[sh denied]" in last_reply(client, alice, chat["id"])["content"]

    actions = [a["action"] for a in client.get("/api/audit", headers=alice).json()]
    for expected in ("approval.approved", "bypass.granted", "bypass.used", "bypass.revoked"):
        assert expected in actions
    assert client.get("/api/audit", headers=bob).status_code == 403


def test_safe_commands_and_writes_inside_cwd_pass(client, alice, fake, tmp_path):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "!sh ls -la")
    settle(client)
    fake_cwd = fake.calls[-1].cwd
    cwd = f"{fake_cwd}/a.txt"
    send(client, alice, chat["id"], f"!write {cwd}")
    settle(client)
    assert "[write ok]" in last_reply(client, alice, chat["id"])["content"]

    send(client, alice, chat["id"], f"!write {tmp_path}/elsewhere.txt")
    card = pending_card(client, alice, chat["id"])
    assert card["meta"]["categories"][0]["id"] == "write_outside_repo"
    client.post(
        f"/api/approvals/{card['meta']['approval_id']}", json={"approve": True}, headers=alice
    )
    settle(client)


def test_interrupt_cancels_pending_approval(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "!sh git push --force")
    card = pending_card(client, alice, chat["id"])
    assert (
        client.post(f"/api/chats/{chat['id']}/interrupt", json={}, headers=alice).status_code == 204
    )
    settle(client)
    cards = [m for m in messages(client, alice, chat["id"]) if m["id"] == card["id"]]
    assert cards[0]["meta"]["status"] == "cancelled"


def test_project_rules_can_disable_builtins(client, alice, fake):
    project = client.post("/api/projects", json={"name": "lab"}, headers=alice).json()
    client.patch(
        f"/api/projects/{project['id']}",
        json={"danger_config": {"disabled": ["delete_files"]}},
        headers=alice,
    )
    bot = make_bot(client, alice)
    group = client.post(
        "/api/chats",
        json={"kind": "group", "project_id": project["id"], "bot_ids": [bot["id"]]},
        headers=alice,
    ).json()
    send(client, alice, group["id"], "@Coder !sh rm junk")
    settle(client)
    assert not [m for m in messages(client, alice, group["id"]) if m["kind"] == "approval"]


def test_get_secret_requires_approval_and_is_audited(client, alice, fake, inproc_mcp):
    var = client.post(
        "/api/env-vars",
        json={"name": "DB_PASSWORD", "value": "s3cret!", "sensitive": True},
        headers=alice,
    ).json()
    bot = make_bot(client, alice, env_var_ids=[var["id"]])
    chat = open_dm(client, alice, bot["id"])

    send(client, alice, chat["id"], '!mcp get_secret {"name": "DB_PASSWORD"}')
    card = pending_card(client, alice, chat["id"])
    assert card["meta"]["categories"][0]["id"] == "read_secret"
    assert "DB_PASSWORD" not in fake.calls[-1].env
    client.post(
        f"/api/approvals/{card['meta']['approval_id']}", json={"approve": True}, headers=alice
    )
    settle(client)
    assert "s3cret!" in last_reply(client, alice, chat["id"])["content"]

    send(client, alice, chat["id"], '!mcp get_secret {"name": "OTHER"}')
    settle(client)
    assert "没有绑定" in last_reply(client, alice, chat["id"])["content"]

    log = client.get(f"/api/audit?chat_id={chat['id']}", headers=alice).json()
    reads = [a for a in log if a["action"] == "secret.read"]
    assert reads and reads[0]["detail"] == {"name": "DB_PASSWORD"}
    assert "s3cret!" not in json.dumps(log)


def test_internal_endpoint_requires_live_run_token(client):
    resp = client.post(
        "/api/internal/mcp/get_secret", json={"name": "X"}, headers={"Authorization": "Bearer no"}
    )
    assert resp.status_code == 401
