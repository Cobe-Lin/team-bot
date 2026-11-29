"""Turn queueing: scoped stop, the server-wide turn limit and per-folder locks."""

from helpers import make_bot, messages, open_dm, send, settle, wait_for
from test_projects import make_group, make_project


def _chat(client, headers, chat_id):
    return client.get(f"/api/chats/{chat_id}", headers=headers).json()


def _busy(client, headers, chat_id):
    return _chat(client, headers, chat_id)["busy_bot_ids"]


def _user_id(client, headers, email):
    users = client.get("/api/users", headers=headers).json()
    return next(u["id"] for u in users if u["email"] == email)


def _shared_group(client, alice, bob):
    bot = make_bot(client, alice, visibility="public", allow_reference=True)
    project = make_project(client, alice)
    bob_id = _user_id(client, alice, "bob@x.com")
    chat = make_group(client, alice, project["id"], user_ids=[bob_id], bot_ids=[bot["id"]])
    return bot, chat


def test_stop_drops_only_the_stoppers_own_queued_requests(client, alice, bob, fake):
    bot, chat = _shared_group(client, alice, bob)
    cid, mention = chat["id"], [bot["id"]]
    send(client, alice, cid, "go\n!sleep 10", mentions=mention)
    wait_for(lambda: _busy(client, alice, cid))
    send(client, bob, cid, "bob-task", mentions=mention)
    send(client, alice, cid, "alice-extra", mentions=mention)

    client.post(f"/api/chats/{cid}/interrupt", json={"bot_id": bot["id"]}, headers=alice)
    settle(client)
    assert len(fake.calls) == 2
    assert "bob-task" in fake.calls[1].prompt
    assert "alice-extra" not in fake.calls[1].prompt


def test_stop_by_the_only_requester_drops_the_queue(client, alice, fake):
    bot = make_bot(client, alice)
    cid = open_dm(client, alice, bot["id"])["id"]
    send(client, alice, cid, "!sleep 10")
    wait_for(lambda: _busy(client, alice, cid))
    send(client, alice, cid, "more")
    client.post(f"/api/chats/{cid}/interrupt", json={}, headers=alice)
    settle(client)
    assert len(fake.calls) == 1
    # A later message is answered without the withdrawn one.
    send(client, alice, cid, "fresh")
    settle(client)
    assert fake.calls[1].prompt == "fresh"


def test_turns_wait_for_a_free_slot(client, alice, fake):
    client.app.state.settings.max_turns = 1
    first = open_dm(client, alice, make_bot(client, alice)["id"])["id"]
    bot2 = make_bot(client, alice, name="Other")
    second = open_dm(client, alice, bot2["id"])["id"]

    send(client, alice, first, "!sleep 10")
    wait_for(lambda: _busy(client, alice, first))
    send(client, alice, second, "waiting")
    wait_for(lambda: _chat(client, alice, second)["queued_bot_ids"] == [bot2["id"]])
    assert _busy(client, alice, second) == [bot2["id"]]
    assert len(fake.calls) == 1

    client.post(f"/api/chats/{first}/interrupt", json={}, headers=alice)
    settle(client)
    assert [c.prompt for c in fake.calls][1] == "waiting"
    assert messages(client, alice, second)[-1]["content"] == "echo: waiting\n"


def test_stopping_a_queued_turn_gives_up_the_wait(client, alice, fake):
    client.app.state.settings.max_turns = 1
    first = open_dm(client, alice, make_bot(client, alice)["id"])["id"]
    second = open_dm(client, alice, make_bot(client, alice, name="Other")["id"])["id"]
    send(client, alice, first, "!sleep 10")
    wait_for(lambda: _busy(client, alice, first))
    send(client, alice, second, "never")
    wait_for(lambda: _chat(client, alice, second)["queued_bot_ids"])

    client.post(f"/api/chats/{second}/interrupt", json={}, headers=alice)
    wait_for(lambda: not _busy(client, alice, second))
    client.post(f"/api/chats/{first}/interrupt", json={}, headers=alice)
    settle(client)
    assert len(fake.calls) == 1


def test_same_bot_in_one_project_folder_takes_turns(client, alice, fake):
    bot = make_bot(client, alice)
    project = make_project(client, alice)
    one = make_group(client, alice, project["id"], bot_ids=[bot["id"]])["id"]
    two = make_group(client, alice, project["id"], title="two", bot_ids=[bot["id"]])["id"]

    send(client, alice, one, "go\n!sleep 10", mentions=[bot["id"]])
    wait_for(lambda: _busy(client, alice, one))
    send(client, alice, two, "after", mentions=[bot["id"]])
    wait_for(lambda: _chat(client, alice, two)["queued_bot_ids"] == [bot["id"]])
    assert len(fake.calls) == 1

    client.post(f"/api/chats/{one}/interrupt", json={}, headers=alice)
    settle(client)
    assert len(fake.calls) == 2 and "after" in fake.calls[1].prompt


def test_private_folders_run_in_parallel(client, alice, bob, fake):
    """Separate DMs with one bot work in their own folders, so never wait."""
    bot = make_bot(client, alice, visibility="public", allow_reference=True)
    one = open_dm(client, alice, bot["id"])["id"]
    two = open_dm(client, bob, bot["id"])["id"]
    send(client, alice, one, "!sleep 10")
    wait_for(lambda: _busy(client, alice, one))
    send(client, bob, two, "parallel")
    wait_for(lambda: len(fake.calls) == 2)
    assert _chat(client, bob, two)["queued_bot_ids"] == []
    client.post(f"/api/chats/{one}/interrupt", json={}, headers=alice)
    settle(client)


def test_stop_single_bot_in_multi_bot_group_leaves_other_running(client, alice, fake):
    bot_a = make_bot(client, alice, name="BotA")
    bot_b = make_bot(client, alice, name="BotB")
    project = make_project(client, alice)
    chat = make_group(client, alice, project["id"], bot_ids=[bot_a["id"], bot_b["id"]])
    cid = chat["id"]

    send(client, alice, cid, "work a\n!sleep 10", mentions=[bot_a["id"]])
    send(client, alice, cid, "work b\n!sleep 0.3", mentions=[bot_b["id"]])
    wait_for(lambda: set(_busy(client, alice, cid)) == {bot_a["id"], bot_b["id"]})

    # Stopping only BotA must interrupt BotA while BotB finishes cleanly.
    r = client.post(f"/api/chats/{cid}/interrupt", json={"bot_id": bot_a["id"]}, headers=alice)
    assert r.status_code == 204
    settle(client)

    replies = {m["bot_id"]: m for m in messages(client, alice, cid) if m["bot_id"] is not None}
    assert replies[bot_a["id"]]["status"] == "interrupted"
    assert replies[bot_b["id"]]["status"] == "done"
    assert "work b" in replies[bot_b["id"]]["content"]
