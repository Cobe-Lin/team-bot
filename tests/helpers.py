"""Shared helpers for chat-related API tests."""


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
