import time

import pytest
from helpers import make_bot, messages, open_dm, send, settle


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


def test_session_from_an_older_tool_set_is_not_resumed(client, alice, fake):
    """A resumed session keeps old tool schemas, so a tool change starts afresh."""
    from team_bot.models import ChatMember

    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "hello")
    settle(client)
    with client.app.state.session_factory() as session:
        member = session.query(ChatMember).filter_by(chat_id=chat["id"], bot_id=bot["id"]).one()
        member.driver_key = member.driver_key.replace("@", "@old", 1)
        session.commit()
    send(client, alice, chat["id"], "again")
    settle(client)
    assert fake.calls[1].resume is None


def test_chat_list_unread_and_read(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "hi")
    settle(client)
    listed = client.get("/api/chats", headers=alice).json()
    assert listed[0]["unread"] == 1 and listed[0]["last_message"] == "echo: hi"
    client.post(f"/api/chats/{chat['id']}/read", headers=alice)
    assert client.get("/api/chats", headers=alice).json()[0]["unread"] == 0


def test_reply_finished_after_reading_is_still_unread(client, alice, fake):
    """Reading while the bot is still writing must not swallow its reply."""
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "!sleep 0.5\nhi")
    deadline = time.time() + 5
    while not client.get("/api/chats", headers=alice).json()[0]["busy"]:
        assert time.time() < deadline
        time.sleep(0.02)
    client.post(f"/api/chats/{chat['id']}/read", headers=alice)
    assert client.get("/api/chats", headers=alice).json()[0]["unread"] == 1
    settle(client)
    listed = client.get("/api/chats", headers=alice).json()[0]
    assert listed["unread"] == 1 and not listed["busy"]


def test_reply_records_thinking_tools_and_timing(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "!think 先看看目录\n!sh ls\ndone")
    settle(client)
    reply = messages(client, alice, chat["id"])[-1]
    # History pages leave tool outputs out; the message itself has them.
    slim = reply["meta"]
    assert slim["trimmed"] is True and slim["thinking"] == "先看看目录"
    assert "output" not in slim["tools"][0] and slim["tools"][0]["has_output"] is True
    resp = client.get(f"/api/chats/{chat['id']}/messages/{reply['id']}", headers=alice)
    meta = resp.json()["meta"]
    assert "trimmed" not in meta and meta["thinking"] == "先看看目录"
    tool = meta["tools"][0]
    assert tool["name"] == "Bash" and tool["ok"] is True and tool["output"] == "ran"
    assert tool["started_at"] <= tool["finished_at"]
    assert meta["started_at"] <= meta["finished_at"]


def test_trim_trace_shortens_long_reasoning_only_when_finished():
    from team_bot.chats.service import THINKING_PREVIEW, trim_trace

    long = {"status": "done", "meta": {"thinking": "想" * 1000, "tools": []}}
    slim = trim_trace(long)["meta"]
    assert slim["trimmed"] and len(slim["thinking"]) == THINKING_PREVIEW
    assert len(long["meta"]["thinking"]) == 1000
    short = {"status": "done", "meta": {"thinking": "想", "tools": [{"id": "t", "input": "x"}]}}
    assert trim_trace(short) is short
    streaming = {"status": "streaming", "meta": {"thinking": "想" * 1000}}
    assert trim_trace(streaming) is streaming


def test_restart_marks_unfinished_replies_interrupted(client, alice, fake):
    from team_bot.chats.runner import recover_interrupted
    from team_bot.models import Message

    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "hi")
    settle(client)
    with client.app.state.session_factory() as session:
        msg = session.query(Message).filter_by(chat_id=chat["id"], bot_id=bot["id"]).one()
        msg.status = "streaming"
        session.commit()
        assert recover_interrupted(session) == 1
    reply = messages(client, alice, chat["id"])[-1]
    assert reply["status"] == "interrupted" and "中断" in reply["meta"]["error"]


def test_access_control(client, alice, bob, fake):
    bot = make_bot(client, alice)
    assert client.post("/api/chats", json={"bot_id": bot["id"]}, headers=bob).status_code == 404
    chat = open_dm(client, alice, bot["id"])
    assert client.get(f"/api/chats/{chat['id']}", headers=bob).status_code == 404
    assert client.get(f"/api/chats/{chat['id']}/messages", headers=bob).status_code == 404
    assert client.get(f"/api/chats/{chat['id']}/messages/1", headers=bob).status_code == 404
    assert client.get(f"/api/chats/{chat['id']}/messages/99999", headers=alice).status_code == 404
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
    assert client.get(url, headers=alice).headers["content-disposition"].startswith("attachment")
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

    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/api/ws?token=bad") as ws,
    ):
        ws.receive_text()
    assert exc.value.code == 4401


def test_slim_broadcast_drops_older_finished_tool_payloads():
    from team_bot.chats.service import slim_broadcast

    tools = [
        {
            "id": f"t{i}",
            "name": "Bash",
            "summary": f"cmd {i}",
            "ok": True,
            "input": "x",
            "output": "y",
        }
        for i in range(5)
    ]
    tools.append({"id": "t5", "name": "Bash", "summary": "running", "ok": None, "input": "z"})
    msg = {"status": "streaming", "meta": {"tools": tools, "thinking": "abc"}}
    slim = slim_broadcast(msg)["meta"]["tools"]
    # Older finished tools drop bulky input/output; the last 3 keep full details.
    assert "input" not in slim[0] and "output" not in slim[0]
    assert "input" not in slim[2] and "output" not in slim[2]
    assert slim[3]["output"] == "y"
    assert slim[4]["output"] == "y"
    assert slim[5]["input"] == "z"

    done = {"status": "done", "meta": {"tools": tools[:1], "thinking": "abc"}}
    assert slim_broadcast(done)["meta"]["trimmed"] is True


def test_delete_chat(client, alice, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    assert client.delete(f"/api/chats/{chat['id']}", headers=alice).status_code == 204
    assert client.get("/api/chats", headers=alice).json() == []


def test_deleting_user_removes_their_dms(client, alice, bob, fake):
    from sqlalchemy import func, select

    from team_bot.models import Chat

    bot = make_bot(client, bob)
    open_dm(client, bob, bot["id"])
    bob_id = client.get("/api/auth/me", headers=bob).json()["id"]
    assert client.delete(f"/api/admin/users/{bob_id}", headers=alice).status_code == 204
    with client.app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Chat)) == 0


def test_bot_sends_workspace_file(client, alice, bob, fake, inproc_mcp):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    home = client.app.state.settings.home
    workspace = home / "workspaces" / f"chat-{chat['id']}"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "chart.png").write_bytes(b"\x89PNG fake")
    (home / "secret.txt").write_text("nope")

    send(client, alice, chat["id"], '!mcp send_file {"path": "chart.png"}')
    settle(client)
    reply = messages(client, alice, chat["id"])[-1]
    assert "已发送 chart.png" in reply["content"]
    [att] = reply["meta"]["attachments"]
    assert att["filename"] == "chart.png" and att["content_type"] == "image/png"
    url = f"/api/chats/{chat['id']}/attachments/{att['id']}"
    assert client.get(url, headers=alice).content == b"\x89PNG fake"
    assert client.get(url, headers=bob).status_code == 404

    for path in ("../../secret.txt", str(home / "secret.txt"), "missing.txt"):
        send(client, alice, chat["id"], f'!mcp send_file {{"path": "{path}"}}')
        settle(client)
        reply = messages(client, alice, chat["id"])[-1]
        assert "send_file error" in reply["content"]
        assert not reply["meta"].get("attachments")


@pytest.mark.parametrize(
    ("name", "kind", "download", "disposition"),
    [
        ("a.png", "image/png", False, "inline"),
        ("a.png", "image/png", True, "attachment"),
        ("a.mp4", "video/mp4", False, "inline"),
        ("a.svg", "image/svg+xml", False, "attachment"),
        ("a.html", "text/html", False, "attachment"),
    ],
)
def test_attachment_disposition(client, alice, fake, name, kind, download, disposition):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    up = client.post(
        f"/api/chats/{chat['id']}/attachments",
        files={"file": (name, b"data", kind)},
        headers=alice,
    ).json()
    query = "?download=1" if download else ""
    resp = client.get(f"/api/chats/{chat['id']}/attachments/{up['id']}{query}", headers=alice)
    assert resp.headers["content-disposition"].startswith(disposition)
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_reveal_attachment_opens_folder(client, alice, bob, fake, monkeypatch):
    from team_bot.chats import routes as chat_routes

    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    up = client.post(
        f"/api/chats/{chat['id']}/attachments",
        files={"file": ("demo.txt", b"hello", "text/plain")},
        headers=alice,
    ).json()
    url = f"/api/chats/{chat['id']}/attachments/{up['id']}/reveal"

    revealed = []
    monkeypatch.setattr(chat_routes, "reveal_in_file_manager", lambda path: revealed.append(path))
    # Only chat members may reveal; the file is opened with its full path.
    assert client.post(url, headers=bob).status_code == 404
    assert client.post(url, headers=alice).json() == {"ok": True}
    assert len(revealed) == 1 and revealed[0].name.endswith("demo.txt")

    # A missing file manager surfaces as a readable message, not a crash.
    def boom(path):
        raise RuntimeError("没有可用的文件管理器命令")

    monkeypatch.setattr(chat_routes, "reveal_in_file_manager", boom)
    out = client.post(url, headers=alice).json()
    assert out == {"ok": False, "error": "没有可用的文件管理器命令"}


def test_message_search(client, alice, bob, fake):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "周报已经发给张三了")
    settle(client)
    send(client, alice, chat["id"], "下周的主题是 QUARTERLY review")
    settle(client)
    url = f"/api/chats/{chat['id']}/messages/search"

    assert client.get(url, params={"q": "周报"}, headers=bob).status_code == 404
    hits = client.get(url, params={"q": "周报"}, headers=alice).json()
    assert [m for m in hits if m["user_id"]][0]["content"] == "周报已经发给张三了"
    # ASCII matching is case-insensitive in SQLite.
    assert any(
        "QUARTERLY" in m["content"]
        for m in client.get(url, params={"q": "quarterly"}, headers=alice).json()
    )
    # % and _ are matched literally, not as wildcards.
    assert client.get(url, params={"q": "%"}, headers=alice).json() == []
    assert client.get(url, params={"q": "QUARTER_Y"}, headers=alice).json() == []

    # Space-separated tokens match anywhere in the same message (AND semantics).
    multi = client.get(url, params={"q": "下周 review"}, headers=alice).json()
    assert any("QUARTERLY review" in m["content"] for m in multi)

    # Attachment filenames are searchable even when the message text doesn't repeat them.
    att = client.post(
        f"/api/chats/{chat['id']}/attachments",
        files={"file": ("ttunguz-2027-predictions.mp4", b"fake-video", "video/mp4")},
        headers=alice,
    ).json()
    att_msg = client.post(
        f"/api/chats/{chat['id']}/messages",
        json={"content": "成片已发出", "attachment_ids": [att["id"]]},
        headers=alice,
    ).json()
    settle(client)
    by_filename = client.get(url, params={"q": "predictions"}, headers=alice).json()
    assert [m["id"] for m in by_filename if m["user_id"]] == [att_msg["id"]]
    cross_field = client.get(url, params={"q": "成片 2027"}, headers=alice).json()
    assert [m["id"] for m in cross_field if m["user_id"]] == [att_msg["id"]]

    # Cursor pagination (`before` + `X-Has-More`) exposes older matches past the page limit.
    for i in range(3):
        send(client, alice, chat["id"], f"分页测试记录 #{i}")
        settle(client)
    collected: list[dict] = []
    before: int | None = None
    pages = 0
    while True:
        params: dict[str, object] = {"q": "分页测试记录", "limit": 2}
        if before is not None:
            params["before"] = before
        resp = client.get(url, params=params, headers=alice)
        batch = resp.json()
        if before is not None:
            assert all(m["id"] < before for m in batch)
        collected.extend(batch)
        pages += 1
        if resp.headers.get("x-has-more") != "1":
            break
        before = batch[-1]["id"]
    assert pages >= 2
    assert len({m["id"] for m in collected}) == len(collected)
    assert any("#0" in m["content"] for m in collected)


def test_global_message_search_and_time_range(client, alice, bob, fake):
    from datetime import UTC, datetime

    from team_bot.models import Message

    bot_a = make_bot(client, alice, name="情报助手")
    bot_b = make_bot(client, bob, name="Bob私有Bot")
    dm_a = open_dm(client, alice, bot_a["id"])
    dm_b = open_dm(client, bob, bot_b["id"])
    project = client.post("/api/projects", json={"name": "alpha"}, headers=alice).json()
    group_a = client.post(
        "/api/chats",
        json={
            "kind": "group",
            "title": "研发群",
            "project_id": project["id"],
            "bot_ids": [bot_a["id"]],
        },
        headers=alice,
    ).json()

    m1 = client.post(
        f"/api/chats/{dm_a['id']}/messages",
        json={"content": "2027 年度预测初稿"},
        headers=alice,
    ).json()
    settle(client)
    m2 = client.post(
        f"/api/chats/{group_a['id']}/messages",
        json={"content": "2027 预测复盘结论"},
        headers=alice,
    ).json()
    settle(client)
    m3 = client.post(
        f"/api/chats/{group_a['id']}/messages",
        json={"content": "十二月周会纪要"},
        headers=alice,
    ).json()
    settle(client)
    client.post(
        f"/api/chats/{dm_b['id']}/messages",
        json={"content": "2027 机密预测"},
        headers=bob,
    )
    settle(client)

    with client.app.state.session_factory() as session:
        session.get(Message, m1["id"]).created_at = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
        session.get(Message, m2["id"]).created_at = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
        session.get(Message, m3["id"]).created_at = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
        session.commit()

    # Global search spans Alice's DM and group, attaches chat metadata, and never leaks Bob's chat.
    hits = client.get("/api/chats/messages/search", params={"q": "2027"}, headers=alice).json()
    user_hits = [m for m in hits if m["user_id"]]
    assert {m["id"] for m in user_hits} == {m1["id"], m2["id"]}
    by_id = {m["id"]: m for m in user_hits}
    assert by_id[m1["id"]]["chat_title"] == "情报助手"
    assert by_id[m1["id"]]["chat_kind"] == "dm"
    assert by_id[m2["id"]]["chat_title"] == "研发群"
    assert by_id[m2["id"]]["chat_kind"] == "group"
    assert all(m["chat_id"] != dm_b["id"] for m in hits)

    # Bob only sees his own chat.
    bob_hits = client.get("/api/chats/messages/search", params={"q": "2027"}, headers=bob).json()
    assert bob_hits and all(m["chat_id"] == dm_b["id"] for m in bob_hits)

    # Time-range filtering works with keywords and without keywords (date-only browsing).
    dec_hits = client.get(
        "/api/chats/messages/search",
        params={"q": "2027", "since": "2026-12-01", "until": "2026-12-03"},
        headers=alice,
    ).json()
    assert [m["id"] for m in dec_hits if m["user_id"]] == [m2["id"]]

    date_only = client.get(
        f"/api/chats/{group_a['id']}/messages/search",
        params={"since": "2026-12-04T00:00:00Z", "until": "2026-12-06T00:00:00Z"},
        headers=alice,
    ).json()
    assert [m["id"] for m in date_only if m["user_id"]] == [m3["id"]]

    # Invalid inverted range returns 422.
    bad = client.get(
        "/api/chats/messages/search",
        params={"q": "2027", "since": "2026-12-08", "until": "2026-12-01"},
        headers=alice,
    )
    assert bad.status_code == 422
