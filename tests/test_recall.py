"""Recalling messages: who may, what is removed, and what bots and shares see."""

from datetime import timedelta
from pathlib import Path

from helpers import make_bot, messages, open_dm, send, settle

from team_bot.db import utcnow
from team_bot.models import Attachment, Message


def _recall(client, headers, chat_id, message_id):
    return client.post(f"/api/chats/{chat_id}/messages/{message_id}/recall", headers=headers)


def test_recall_removes_text_files_and_quotes(client, alice, bob, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    up = client.post(
        f"/api/chats/{chat['id']}/attachments",
        files={"file": ("secret.txt", b"oops", "text/plain")},
        headers=alice,
    ).json()
    msg = send(client, alice, chat["id"], "wrong paste", attachment_ids=[up["id"]])
    settle(client)
    reply = messages(client, alice, chat["id"])[-1]
    quoting = send(client, alice, chat["id"], "see above", quote_id=msg["id"])
    settle(client)
    with client.app.state.session_factory() as session:
        path = Path(session.get(Attachment, up["id"]).path)
    assert path.is_file()

    assert _recall(client, bob, chat["id"], msg["id"]).status_code == 404
    assert _recall(client, alice, chat["id"], reply["id"]).status_code == 403
    resp = _recall(client, alice, chat["id"], msg["id"])
    assert resp.status_code == 200
    assert resp.json()["kind"] == "recalled" and resp.json()["content"] == ""
    assert "attachments" not in resp.json()["meta"]
    assert not path.exists()
    assert (
        client.get(f"/api/chats/{chat['id']}/attachments/{up['id']}", headers=alice).status_code
        == 404
    )

    rows = {m["id"]: m for m in messages(client, alice, chat["id"])}
    assert rows[msg["id"]]["kind"] == "recalled"
    assert rows[quoting["id"]]["meta"]["quote"]["excerpt"] == "该消息已撤回"
    # Already recalled, and can no longer be quoted.
    assert _recall(client, alice, chat["id"], msg["id"]).status_code == 409
    bad = client.post(
        f"/api/chats/{chat['id']}/messages",
        json={"content": "again", "quote_id": msg["id"]},
        headers=alice,
    )
    assert bad.status_code == 422 and bad.json()["detail"] == "bad_quote"


def test_bots_never_see_a_recalled_message(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "hello")
    settle(client)
    first = send(client, alice, chat["id"], "my password is hunter2")
    settle(client)
    _recall(client, alice, chat["id"], first["id"])
    # A fresh session gets the topic handed over; the recalled text is not in it.
    with client.app.state.session_factory() as session:
        from team_bot.models import ChatMember

        member = session.query(ChatMember).filter_by(chat_id=chat["id"], bot_id=bot["id"]).one()
        member.driver_session = None
        member.driver_key = None
        session.commit()
    send(client, alice, chat["id"], "what did I say?")
    settle(client)
    last = fake.calls[-1]
    # The bot's own earlier reply is kept; the user's recalled line is not.
    lines = last.history.split("\n\n")
    assert not any("hunter2" in line and not line.startswith("你:") for line in lines)
    assert "hello" in last.history


def test_recall_window_and_shares(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    old = send(client, alice, chat["id"], "old one")
    keep = send(client, alice, chat["id"], "keep me")
    settle(client)
    share = client.post(
        f"/api/chats/{chat['id']}/shares",
        json={"message_ids": [keep["id"], old["id"]]},
        headers=alice,
    ).json()
    assert _recall(client, alice, chat["id"], keep["id"]).status_code == 200
    view = client.get(f"/api/shares/{share['token']}", headers=alice).json()
    assert [m["id"] for m in view["messages"]] == [old["id"]]

    with client.app.state.session_factory() as session:
        session.get(Message, old["id"]).created_at = utcnow() - timedelta(hours=25)
        session.commit()
    resp = _recall(client, alice, chat["id"], old["id"])
    assert resp.status_code == 409 and resp.json()["detail"] == "recall_expired"
