import time

import pytest

from team_bot.harness.fake import FakeDriver
from team_bot.harness.registry import HarnessRegistry


@pytest.fixture
def fake(client):
    driver = FakeDriver()
    client.app.state.harnesses = HarnessRegistry([driver])
    return driver


def make_bot(client, headers, **kw):
    resp = client.post(
        "/api/bots", json={"name": "Coder", "harness": "fake", **kw}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def open_dm(client, headers, bot_id, **kw):
    resp = client.post("/api/chats", json={"bot_id": bot_id, **kw}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def settle(client):
    client.portal.call(client.app.state.runner.drain)


def send(client, headers, chat_id, content, **kw):
    resp = client.post(
        f"/api/chats/{chat_id}/messages", json={"content": content, **kw}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def messages(client, headers, chat_id):
    return client.get(f"/api/chats/{chat_id}/messages", headers=headers).json()


def test_dm_round_trip_and_resume(client, alice, fake):
    bot = make_bot(client, alice, description="写代码的助手")
    chat = open_dm(client, alice, bot["id"])
    assert chat["title"] == "Coder"
    assert open_dm(client, alice, bot["id"])["id"] == chat["id"]

    send(client, alice, chat["id"], "hello")
    settle(client)
    msgs = messages(client, alice, chat["id"])
    assert [m["content"] for m in msgs] == ["hello", "echo: hello\n"]
    assert msgs[1]["status"] == "done" and msgs[1]["bot_id"] == bot["id"]
    first = fake.calls[0]
    assert first.prompt == "hello" and first.resume is None
    assert "写代码的助手" in first.system_prompt
    assert first.cwd.endswith(f"workspaces/chat-{chat['id']}")

    send(client, alice, chat["id"], "again")
    settle(client)
    assert fake.calls[1].prompt == "again"
    assert fake.calls[1].resume and fake.calls[1].resume.startswith("fake-")


def test_chat_list_unread_and_read(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "hi")
    settle(client)
    listed = client.get("/api/chats", headers=alice).json()
    assert listed[0]["unread"] == 1 and listed[0]["last_message"] == "echo: hi"
    client.post(f"/api/chats/{chat['id']}/read", headers=alice)
    assert client.get("/api/chats", headers=alice).json()[0]["unread"] == 0


def test_access_control(client, alice, bob, fake):
    bot = make_bot(client, alice)
    assert client.post("/api/chats", json={"bot_id": bot["id"]}, headers=bob).status_code == 404
    chat = open_dm(client, alice, bot["id"])
    assert client.get(f"/api/chats/{chat['id']}", headers=bob).status_code == 404
    assert client.get(f"/api/chats/{chat['id']}/messages", headers=bob).status_code == 404
    resp = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "x"}, headers=bob)
    assert resp.status_code == 404
    client.patch(
        f"/api/bots/{bot['id']}",
        json={"visibility": "public", "allow_reference": True},
        headers=alice,
    )
    assert client.post("/api/chats", json={"bot_id": bot["id"]}, headers=bob).status_code == 201


def test_env_and_api_key_injection(client, alice, fake):
    plain = client.post("/api/env-vars", json={"name": "REGION", "value": "eu"}, headers=alice)
    secret = client.post(
        "/api/env-vars",
        json={"name": "DB_PASSWORD", "value": "s3", "sensitive": True},
        headers=alice,
    )
    bot = make_bot(
        client,
        alice,
        api_key="sk-x",
        env_var_ids=[plain.json()["id"], secret.json()["id"]],
    )
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "go")
    settle(client)
    req = fake.calls[0]
    assert req.env["REGION"] == "eu"
    assert "DB_PASSWORD" not in req.env
    assert "DB_PASSWORD" in req.system_prompt


def test_attachments(client, alice, bob, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    up = client.post(
        f"/api/chats/{chat['id']}/attachments",
        files={"file": ("notes.txt", b"hello file", "text/plain")},
        headers=alice,
    ).json()
    msg = send(client, alice, chat["id"], "read this", attachment_ids=[up["id"]])
    assert msg["meta"]["attachments"][0]["filename"] == "notes.txt"
    settle(client)
    assert "[附件 notes.txt:" in fake.calls[0].prompt
    url = f"/api/chats/{chat['id']}/attachments/{up['id']}"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=alice).content == b"hello file"
    token = alice["Authorization"].split()[1]
    assert client.get(f"{url}?token={token}").status_code == 200
    assert client.get(url, headers=bob).status_code == 404
    empty = client.post(f"/api/chats/{chat['id']}/messages", json={"content": " "}, headers=alice)
    assert empty.status_code == 422


def test_failure_and_interrupt(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "!fail")
    settle(client)
    reply = messages(client, alice, chat["id"])[-1]
    assert reply["status"] == "error" and reply["meta"]["error"] == "fake failure"

    send(client, alice, chat["id"], "!sleep 10")
    deadline = time.time() + 5
    while not client.get(f"/api/chats/{chat['id']}", headers=alice).json()["busy_bot_ids"]:
        assert time.time() < deadline
        time.sleep(0.02)
    client.post(f"/api/chats/{chat['id']}/interrupt", json={}, headers=alice)
    settle(client)
    assert messages(client, alice, chat["id"])[-1]["status"] == "interrupted"


def test_websocket_events(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    token = alice["Authorization"].split()[1]
    with client.websocket_connect(f"/api/ws?token={token}") as ws:
        ws.send_text("ping")
        assert ws.receive_json() == {"type": "pong"}
        send(client, alice, chat["id"], "yo")
        settle(client)
        seen = []
        while not seen or seen[-1] != ("bot.status", "idle"):
            event = ws.receive_json()
            seen.append((event["type"], event.get("state")))
    kinds = [k for k, _ in seen]
    assert kinds[0] == "message.created"
    assert "message.delta" in kinds and "message.updated" in kinds


def test_websocket_rejects_bad_token(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/ws?token=bad") as ws:
        ws.receive_text()


def test_delete_chat(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    assert client.delete(f"/api/chats/{chat['id']}", headers=alice).status_code == 204
    assert client.get("/api/chats", headers=alice).json() == []
