from helpers import make_bot, messages, open_dm, send, settle


def _chat_with_reply(client, alice):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    up = client.post(
        f"/api/chats/{chat['id']}/attachments",
        files={"file": ("chart.png", b"\x89PNG fake", "image/png")},
        headers=alice,
    ).json()
    send(client, alice, chat["id"], "统计一下", attachment_ids=[up["id"]])
    send(client, alice, chat["id"], "这条不分享")
    settle(client)
    return chat, messages(client, alice, chat["id"]), up


def test_share_shows_only_chosen_messages_without_process(client, alice, bob, fake):
    chat, msgs, _ = _chat_with_reply(client, alice)
    reply = next(m for m in msgs if m["bot_id"])
    chosen = [reply["id"], msgs[0]["id"]]
    resp = client.post(
        f"/api/chats/{chat['id']}/shares", json={"message_ids": chosen}, headers=alice
    )
    assert resp.status_code == 201, resp.text
    share = resp.json()
    assert share["path"] == f"/s/{share['token']}" and share["message_count"] == 2
    assert share["visibility"] == "login"

    assert client.get(f"/api/shares/{share['token']}").status_code == 401
    view = client.get(f"/api/shares/{share['token']}", headers=bob).json()
    assert [m["id"] for m in view["messages"]] == sorted(chosen)
    assert view["messages"][0]["sender_kind"] == "user"
    assert view["messages"][0]["attachments"][0]["filename"] == "chart.png"
    assert "meta" not in view["messages"][1] and "tools" not in view["messages"][1]
    assert view["is_creator"] is False and view["creator_name"] == "Alice"
    assert client.get(f"/api/shares/{share['token']}", headers=alice).json()["is_creator"]


def test_public_share_and_attachment_access(client, alice, bob, fake):
    chat, msgs, up = _chat_with_reply(client, alice)
    share = client.post(
        f"/api/chats/{chat['id']}/shares",
        json={"message_ids": [msgs[0]["id"]], "visibility": "public", "title": "周报"},
        headers=alice,
    ).json()
    view = client.get(f"/api/shares/{share['token']}").json()
    assert view["title"] == "周报"
    url = f"/api/shares/{share['token']}/attachments/{up['id']}"
    resp = client.get(url)
    assert resp.status_code == 200 and resp.content == b"\x89PNG fake"
    assert resp.headers["content-disposition"].startswith("inline")
    assert resp.headers["x-content-type-options"] == "nosniff"

    other = client.post(
        f"/api/chats/{chat['id']}/attachments",
        files={"file": ("secret.txt", b"secret", "text/plain")},
        headers=alice,
    ).json()
    send(client, alice, chat["id"], "x", attachment_ids=[other["id"]])
    assert client.get(f"/api/shares/{share['token']}/attachments/{other['id']}").status_code == 404


def test_login_share_attachment_needs_access_token(client, alice, bob, fake):
    chat, msgs, up = _chat_with_reply(client, alice)
    share = client.post(
        f"/api/chats/{chat['id']}/shares", json={"message_ids": [msgs[0]["id"]]}, headers=alice
    ).json()
    url = f"/api/shares/{share['token']}/attachments/{up['id']}"
    assert client.get(url).status_code == 401
    token = bob["Authorization"].split()[1]
    assert client.get(f"{url}?access={token}").status_code == 200


def test_only_members_share_and_only_their_messages(client, alice, bob, fake):
    chat, msgs, _ = _chat_with_reply(client, alice)
    url = f"/api/chats/{chat['id']}/shares"
    assert client.post(url, json={"message_ids": [msgs[0]["id"]]}, headers=bob).status_code == 404
    bot = make_bot(client, bob)
    other = open_dm(client, bob, bot["id"])
    theirs = send(client, bob, other["id"], "bob 的消息")
    resp = client.post(url, json={"message_ids": [theirs["id"]]}, headers=alice)
    assert resp.status_code == 422
    assert client.post(url, json={"message_ids": []}, headers=alice).status_code == 422


def test_revoke_and_list(client, alice, bob, fake):
    chat, msgs, _ = _chat_with_reply(client, alice)
    url = f"/api/chats/{chat['id']}/shares"
    share = client.post(url, json={"message_ids": [msgs[0]["id"]]}, headers=alice).json()
    assert [s["token"] for s in client.get(url, headers=alice).json()] == [share["token"]]
    assert client.delete(f"/api/shares/{share['token']}", headers=bob).status_code == 403
    assert client.delete(f"/api/shares/{share['token']}", headers=alice).status_code == 204
    assert client.get(f"/api/shares/{share['token']}", headers=alice).status_code == 404
    assert client.get(url, headers=alice).json() == []
