"""Bots reading back through a chat, the way a person scrolls up."""

from types import SimpleNamespace

from helpers import make_bot, messages, send, settle
from test_projects import make_group, make_project

from team_bot.chats import runner as runner_module
from team_bot.models import Message
from team_bot.tools.registry import ToolError, call_tool


def _group_with_late_helper(client, alice, fake):
    """Alice works with Coder, then adds Helper to the group mid-conversation."""
    project = make_project(client, alice)
    coder = make_bot(client, alice, name="Coder")
    helper = make_bot(client, alice, name="Helper")
    group = make_group(client, alice, project["id"], title="网店", bot_ids=[coder["id"]])
    gid = group["id"]
    send(client, alice, gid, "@Coder 首页的支付按钮颜色改成 #FF6600，文件在 web/pay.css")
    settle(client)
    session = client.app.state.session_factory()
    session.add(
        Message(
            chat_id=gid,
            bot_id=coder["id"],
            content="已改好支付按钮",
            meta={
                "thinking": "先找到 pay.css 里的按钮样式",
                "tools": [
                    {"name": "Bash", "input": "grep -n btn web/pay.css", "output": "12: .btn"},
                    {
                        "name": "mcp__team-bot__get_secret",
                        "input": "LEAKED-IN",
                        "output": "LEAKED-OUT",
                        "ok": True,
                    },
                ],
            },
        )
    )
    session.commit()
    session.close()
    resp = client.post(f"/api/chats/{gid}/members", json={"bot_id": helper["id"]}, headers=alice)
    assert resp.status_code == 201, resp.text
    return gid, coder, helper


def _ask(client, headers, gid, helper, text, tool, args):
    """Mentions Helper, then runs ``tool`` as Helper's turn would.

    The fake engine echoes the human message, which would hide a tool result
    in a group reply, so the tool is called directly with the turn's identity.
    """
    send(client, headers, gid, text)
    settle(client)
    reply = messages(client, headers, gid)[-1]
    assert reply["bot_id"] == helper["id"]
    run = SimpleNamespace(chat_id=gid, bot_id=helper["id"], message_id=reply["id"])
    try:
        return client.portal.call(call_tool, client.app.state, run, tool, args)
    except ToolError as exc:
        return f"error: {exc}"


def test_late_bot_reads_history_from_before_it_joined(client, alice, fake):
    gid, coder, helper = _group_with_late_helper(client, alice, fake)

    page = _ask(client, alice, gid, helper, "@Helper 帮 Coder 看看", "read_chat_history", {})
    assert "支付按钮颜色改成 #FF6600" in page
    assert "Coder: 已改好支付按钮 [处理过程 2 步]" in page
    assert "邀请 Helper 加入了群聊" in page
    assert "已经到会话开头" in page
    # Helper's own reply in progress is not part of what it reads.
    assert "Alice: @Helper 帮 Coder 看看" in page and "Helper:" not in page

    found = _ask(
        client, alice, gid, helper, "@Helper 找找", "search_chat", {"query": "pay.css 颜色"}
    )
    assert "#FF6600" in found and "已改好" not in found
    assert "没有找到" in _ask(
        client, alice, gid, helper, "@Helper 再找", "search_chat", {"query": "退款"}
    )

    session = client.app.state.session_factory()
    coder_msg = session.query(Message).filter_by(chat_id=gid, content="已改好支付按钮").one()
    session.close()
    detail = _ask(
        client, alice, gid, helper, "@Helper 细看", "read_message", {"message_id": coder_msg.id}
    )
    assert "思考过程" in detail and "pay.css 里的按钮样式" in detail
    assert "1. Bash" in detail and "grep -n btn web/pay.css" in detail and "12: .btn" in detail
    assert "get_secret" in detail
    assert "LEAKED" not in detail


def test_history_pages_backwards_and_stays_in_the_chat(client, alice, bob, fake):
    gid, coder, helper = _group_with_late_helper(client, alice, fake)
    for i in range(5):
        send(client, alice, gid, f"闲聊 {i}")
    page = _ask(client, alice, gid, helper, "@Helper 翻翻", "read_chat_history", {"limit": 3})
    assert "闲聊 3" in page and "闲聊 4" in page and "闲聊 2" not in page
    before = page.rsplit("before_id=", 1)[1].split("；")[0]
    older = _ask(
        client,
        alice,
        gid,
        helper,
        "@Helper 再往前",
        "read_chat_history",
        {"before_id": int(before), "limit": 3},
    )
    assert "闲聊 0" in older and "闲聊 1" in older and "闲聊 3" not in older

    # Another chat's messages are out of reach.
    other = make_group(
        client,
        bob,
        make_project(client, bob, name="bobs")["id"],
        bot_ids=[make_bot(client, bob)["id"]],
    )
    secret = send(client, bob, other["id"], "别人的群消息")
    out = _ask(
        client, alice, gid, helper, "@Helper 看那条", "read_message", {"message_id": secret["id"]}
    )
    assert "本会话里没有消息" in out
    assert "没有找到" in _ask(
        client, alice, gid, helper, "@Helper 搜", "search_chat", {"query": "别人的群消息"}
    )


def test_long_backlog_is_cut_with_a_pointer(client, alice, fake, monkeypatch):
    monkeypatch.setattr(runner_module, "INBOUND_MAX", 3)
    gid, coder, helper = _group_with_late_helper(client, alice, fake)
    sent = [send(client, alice, gid, f"背景 {i}") for i in range(5)]
    last = send(client, alice, gid, "@Helper 接手一下")
    settle(client)
    prompt = fake.calls[-1].prompt
    assert prompt.endswith("Alice: @Helper 接手一下")
    assert "背景 3" in prompt and "背景 4" in prompt and "背景 2" not in prompt
    assert f"前面还有 3 条新消息未列出（#{sent[0]['id']}–#{sent[2]['id']}）" in prompt
    assert f"before_id={sent[3]['id']}" in prompt
    assert prompt.startswith("[前面还有")
    assert last["id"] > sent[-1]["id"]


def test_system_prompt_tells_bots_to_look_back(client, alice, fake):
    gid, coder, helper = _group_with_late_helper(client, alice, fake)
    send(client, alice, gid, "@Helper 你好")
    settle(client)
    system = fake.calls[-1].system_prompt
    assert "## 查看聊天记录" in system
    assert "search_chat" in system and "read_chat_history" in system and "read_message" in system
