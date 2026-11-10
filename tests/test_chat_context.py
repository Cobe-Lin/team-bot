"""Conversation context: new topics, carrying it across engine or persona
changes, and token usage."""

from helpers import make_bot, messages, open_dm, send, settle

from team_bot.models import ChatMember


def _member(client, chat_id, bot_id):
    session = client.app.state.session_factory()
    return session, session.query(ChatMember).filter_by(chat_id=chat_id, bot_id=bot_id).one()


def test_new_topic_forgets_the_conversation(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "remember 42")
    settle(client)

    resp = client.post(f"/api/chats/{chat['id']}/reset", json={}, headers=alice)
    assert resp.status_code == 204
    note = messages(client, alice, chat["id"])[-1]
    assert note["kind"] == "system" and note["meta"] == {"reset": True}
    assert "新话题" in note["content"]

    send(client, alice, chat["id"], "what number?")
    settle(client)
    assert len(fake.calls) == 2
    assert fake.calls[1].resume is None
    assert fake.calls[1].history == ""
    assert fake.calls[1].prompt == "what number?"


def test_quoting_an_earlier_topic_switches_back_to_its_session(client, alice, fake):
    """In a DM, quoting a message from before a new topic resumes that session."""
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    first = send(client, alice, chat["id"], "remember 42")
    settle(client)
    old_reply = messages(client, alice, chat["id"])[-1]
    old_session = old_reply["meta"]["session"]["id"]

    client.post(f"/api/chats/{chat['id']}/reset", json={}, headers=alice)
    hi = send(client, alice, chat["id"], "hi")
    settle(client)
    new_session = messages(client, alice, chat["id"])[-1]["meta"]["session"]["id"]
    assert fake.calls[1].resume is None and new_session != old_session

    send(client, alice, chat["id"], "what number?", quote_id=old_reply["id"])
    settle(client)
    assert fake.calls[2].resume == old_session
    *_, note, reply = messages(client, alice, chat["id"])
    assert note["kind"] == "system" and note["meta"] == {"session_restored": old_reply["id"]}
    assert reply["meta"]["session"]["id"] == old_session
    session, member = _member(client, chat["id"], bot["id"])
    assert member.context_start == 0
    session.close()

    # Quoting the same topic again is just a quote; quoting the user's own
    # message from the newer topic switches to that one.
    send(client, alice, chat["id"], "again", quote_id=first["id"])
    settle(client)
    assert fake.calls[3].resume == old_session
    assert messages(client, alice, chat["id"])[-2]["kind"] == "text"
    send(client, alice, chat["id"], "back", quote_id=hi["id"])
    settle(client)
    assert fake.calls[4].resume == new_session


def test_new_topic_is_refused_while_a_bot_replies(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    runner = client.app.state.runner
    original = runner.busy_bots
    runner.busy_bots = lambda _chat_id: [bot["id"]]
    try:
        resp = client.post(f"/api/chats/{chat['id']}/reset", json={}, headers=alice)
    finally:
        runner.busy_bots = original
    assert resp.status_code == 409 and resp.json()["detail"] == "bot_busy"


def test_engine_switch_carries_the_conversation(client, alice, fake):
    """A session that cannot be resumed gets the earlier messages instead."""
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "remember 42")
    settle(client)
    assert fake.calls[0].history == ""

    session, member = _member(client, chat["id"], bot["id"])
    member.driver_key = "other-engine@x:/elsewhere"
    session.commit()
    session.close()

    send(client, alice, chat["id"], "what number?")
    settle(client)
    req = fake.calls[1]
    assert req.resume is None and req.prompt == "what number?"
    assert "remember 42" in req.history and "你: echo: remember 42" in req.history
    assert req.fresh_prompt().endswith("下面是新的消息：\n\nwhat number?")
    reply = messages(client, alice, chat["id"])[-1]
    assert reply["meta"]["handoff"] == 2

    send(client, alice, chat["id"], "and now?")
    settle(client)
    assert fake.calls[2].resume, "the new engine's session is resumed from then on"
    assert "handoff" not in messages(client, alice, chat["id"])[-1]["meta"]


def test_history_keeps_the_newest_part(client, alice, fake, monkeypatch):
    from team_bot.chats import runner as runner_mod

    monkeypatch.setattr(runner_mod, "HISTORY_CHARS", 60)
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    for word in ["alpha " * 5, "omega"]:
        send(client, alice, chat["id"], word)
        settle(client)
    session, member = _member(client, chat["id"], bot["id"])
    member.driver_session = "gone"
    member.driver_key = "x"
    session.commit()
    session.close()
    send(client, alice, chat["id"], "next")
    settle(client)
    history = fake.calls[-1].history
    assert "omega" in history and "alpha" not in history


def test_edited_persona_is_flagged_for_a_resumed_session(client, alice, fake):
    bot = make_bot(client, alice, description="v1")
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "hi")
    settle(client)
    resp = client.patch(f"/api/bots/{bot['id']}", json={"description": "v2"}, headers=alice)
    assert resp.status_code == 200, resp.text

    send(client, alice, chat["id"], "hi again")
    settle(client)
    assert fake.calls[1].resume and fake.calls[1].persona_changed
    assert "v2" in fake.calls[1].system_prompt
    assert messages(client, alice, chat["id"])[-1]["meta"]["persona_updated"] is True

    send(client, alice, chat["id"], "third")
    settle(client)
    assert not fake.calls[2].persona_changed


def test_model_change_keeps_the_session(client, alice, fake):
    bot = make_bot(client, alice, model="fake-small")
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "hi")
    settle(client)
    client.patch(f"/api/bots/{bot['id']}", json={"model": "fake-large"}, headers=alice)
    send(client, alice, chat["id"], "hi again")
    settle(client)
    assert fake.calls[1].model == "fake-large"
    assert fake.calls[1].resume and fake.calls[1].resume.startswith("fake-")


def test_usage_is_recorded_on_the_reply(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "!usage 1000 4000\n!usage 3000 4000")
    settle(client)
    reply = messages(client, alice, chat["id"])[-1]
    assert reply["meta"]["usage"] == {"context_tokens": 3000, "context_window": 4000}


def test_bots_learn_to_draw_charts(client, alice, fake):
    """Every bot is told how to add an OpenUI chart block to statistical replies."""
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "本周数据")
    settle(client)
    prompt = fake.calls[0].system_prompt
    assert "## 数据可视化" in prompt
    assert "```openui-lang" in prompt
    assert "BarChart(" in prompt
