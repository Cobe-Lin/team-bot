"""Shared helpers for chat-related API tests."""

import time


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


def wait_for(fn, timeout=5.0):
    """Polls ``fn`` until it returns something truthy."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := fn():
            return result
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


def pending_card(client, headers, chat_id):
    def find():
        cards = [
            m
            for m in messages(client, headers, chat_id)
            if m["kind"] == "approval" and m["meta"]["status"] == "pending"
        ]
        return cards[-1] if cards else None

    return wait_for(find)


def last_reply(client, headers, chat_id):
    texts = [m for m in messages(client, headers, chat_id) if m["bot_id"] and m["kind"] == "text"]
    return texts[-1]


def paste_skill(client, headers, name="s", visibility="private", description="d"):
    """Imports a minimal skill from pasted SKILL.md text."""
    content = f"---\nname: {name}\ndescription: {description}\n---\nbody"
    resp = client.post(
        "/api/extensions/import/paste",
        json={"content": content, "visibility": visibility},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def tool_bot(client, admin_headers):
    """The 后台助手 system bot; only admins can see it."""
    bots = client.get("/api/bots", headers=admin_headers).json()
    return next(b for b in bots if b["system_kind"] == "tool")


def use_fake_tool_bot(client, admin_headers, **fields):
    """Points the 后台助手 at the fake harness (plus any other runtime fields)."""
    bot = tool_bot(client, admin_headers)
    body = {"harness": "fake", "model": "", **fields}
    resp = client.patch(f"/api/bots/{bot['id']}", json=body, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    return resp.json()
