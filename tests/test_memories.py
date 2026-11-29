"""Automatic project-level (group) and per-user bot-level (DM) memories."""

import json
import sqlite3
import sys
from pathlib import Path

from alembic import command as alembic_command
from helpers import make_bot, messages, open_dm, send, settle
from test_projects import make_group, make_project

from team_bot.harness.acp import AcpDriver
from team_bot.harness.base import TurnControl, TurnDone, TurnRequest
from team_bot.memories import service as mem_service
from team_bot.migrate import alembic_config, upgrade
from team_bot.models import Chat, Memory


def _drain_memory(client):
    client.portal.call(client.app.state.memory_extractor.drain)


def _mcp_call(client, headers, chat_id, tool, args, **kw):
    prefix = "\n" if kw.get("mentions") else ""
    send(
        client,
        headers,
        chat_id,
        f"{prefix}!mcp {tool} {json.dumps(args, ensure_ascii=False)}",
        **kw,
    )
    settle(client)
    return messages(client, headers, chat_id)[-1]["content"]


def test_migration_0024_roundtrip(tmp_path):
    """Upgrades 0023 -> 0024 -> 0023 -> 0024 cleanly while keeping existing rows."""
    db = tmp_path / "mem.db"
    url = f"sqlite:///{db}"
    upgrade(url, "0023")
    now = "2026-11-22 00:00:00"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "insert into users (id, email, display_name, password_hash, is_admin, token_version,"
            " created_at) values (1, 'a@x.com', 'Alice', 'x', 1, 0, ?)",
            (now,),
        )
        conn.execute(
            "insert into chats (id, kind, title, created_at, updated_at) values (1, 'dm', '', ?, ?)",
            (now, now),
        )
    upgrade(url)
    with sqlite3.connect(db) as conn:
        assert conn.execute("select memory_cursor from chats where id = 1").fetchone() == (0,)
        tables = {
            row[0] for row in conn.execute("select name from sqlite_master where type='table'")
        }
        assert "memories" in tables
    alembic_command.downgrade(alembic_config(url), "0023")
    upgrade(url)
    with sqlite3.connect(db) as conn:
        assert conn.execute("select id from chats").fetchall() == [(1,)]


def test_group_chat_auto_project_memory_shared_across_bots_and_groups(
    client, alice, bob, fake, inproc_mcp
):
    """Group chats automatically share project-level memory across bots and groups."""
    bot_a = make_bot(client, alice, name="Arch")
    bot_b = make_bot(client, alice, name="Dev")
    proj_a = make_project(client, alice, name="Alpha", dir="alpha")
    proj_b = make_project(client, alice, name="Beta", dir="beta")

    g1 = make_group(
        client, alice, proj_a["id"], title="Alpha 研发", bot_ids=[bot_a["id"], bot_b["id"]]
    )
    g2 = make_group(client, alice, proj_a["id"], title="Alpha 测试", bot_ids=[bot_b["id"]])
    g3 = make_group(client, alice, proj_b["id"], title="Beta 群", bot_ids=[bot_a["id"]])

    # Invite Bob to g1 so Bob can access proj_a memories too.
    resp = client.post(f"/api/chats/{g1['id']}/members", json={"email": "bob@x.com"}, headers=alice)
    assert resp.status_code == 201, resp.text

    # Bot A saves a project memory in g1 via MCP during a real turn.
    _mcp_call(
        client,
        alice,
        g1["id"],
        "save_memory",
        {
            "title": "数据库选型",
            "content": "生产环境用 Postgres，本地开发用 SQLite",
            "category": "架构决策",
        },
        mentions=[bot_a["id"]],
    )
    saved = client.get(f"/api/chats/{g1['id']}/memories", headers=alice).json()["items"]
    assert len(saved) == 1 and saved[0]["title"] == "数据库选型"
    assert saved[0]["source"] == "bot" and saved[0]["created_by_name"] == "Arch"

    # Bot B in g1 and Bot B in g2 (same project) both receive it automatically.
    send(client, alice, g1["id"], "看下配置", mentions=[bot_b["id"]])
    settle(client)
    sys_g1 = fake.calls[-1].system_prompt
    assert "## 项目级记忆" in sys_g1
    assert "数据库选型" in sys_g1
    assert "生产环境用 Postgres" in sys_g1

    send(client, alice, g2["id"], "测试怎么跑", mentions=[bot_b["id"]])
    settle(client)
    sys_g2 = fake.calls[-1].system_prompt
    assert "## 项目级记忆" in sys_g2
    assert "数据库选型" in sys_g2

    # Project B's group chat does NOT see Project A's memory.
    send(client, alice, g3["id"], "你好", mentions=[bot_a["id"]])
    settle(client)
    sys_g3 = fake.calls[-1].system_prompt
    assert "## 项目级记忆" in sys_g3
    assert "数据库选型" not in sys_g3

    # Bob (group member) can view/add/edit Project A memories; cannot view Project B.
    resp = client.get(f"/api/chats/{g1['id']}/memories", headers=bob)
    assert resp.status_code == 200
    body = resp.json()
    assert body["scope"] == "project"
    assert [m["title"] for m in body["items"]] == ["数据库选型"]
    assert body["items"][0]["source"] == "bot"

    assert client.get(f"/api/projects/{proj_a['id']}/memories", headers=bob).status_code == 200
    assert client.get(f"/api/projects/{proj_b['id']}/memories", headers=bob).status_code == 404


def test_dm_auto_bot_memory_isolated_per_user_and_separate_from_groups(
    client, alice, bob, fake, inproc_mcp
):
    """DM memories are isolated per (user, bot) and never leak into other users or groups."""
    bot = make_bot(client, alice, name="Helper", visibility="public", allow_reference=True)
    proj = make_project(client, alice, name="Work", dir="work")
    group = make_group(client, alice, proj["id"], bot_ids=[bot["id"]])

    dm_alice = open_dm(client, alice, bot["id"])
    dm_bob = open_dm(client, bob, bot["id"])

    reply = _mcp_call(
        client,
        alice,
        dm_alice["id"],
        "save_memory",
        {"title": "回复风格", "content": "Alice 喜欢极简要点风格", "category": "用户偏好"},
    )
    assert "已保存到个人记忆" in reply

    # Alice's next DM turn sees her memory.
    send(client, alice, dm_alice["id"], "你好")
    settle(client)
    assert "## 个人私聊记忆" in fake.calls[-1].system_prompt
    assert "Alice 喜欢极简要点风格" in fake.calls[-1].system_prompt

    # Bob's DM with the exact same bot does NOT see Alice's memory.
    send(client, bob, dm_bob["id"], "你好")
    settle(client)
    assert "## 个人私聊记忆" in fake.calls[-1].system_prompt
    assert "Alice 喜欢极简要点风格" not in fake.calls[-1].system_prompt

    # Bob saves his own personal memory with the same bot.
    _mcp_call(
        client,
        bob,
        dm_bob["id"],
        "save_memory",
        {"title": "语言偏好", "content": "Bob 偏好英文代码示例"},
    )
    send(client, bob, dm_bob["id"], "再来")
    settle(client)
    assert "Bob 偏好英文代码示例" in fake.calls[-1].system_prompt
    assert "Alice 喜欢极简要点风格" not in fake.calls[-1].system_prompt

    # Alice's group chat uses project memory, NOT Alice's DM memory.
    send(client, alice, group["id"], "开始", mentions=[bot["id"]])
    settle(client)
    assert "## 项目级记忆" in fake.calls[-1].system_prompt
    assert "Alice 喜欢极简要点风格" not in fake.calls[-1].system_prompt

    # API access isolation: Alice and Bob only see/edit their own DM memories.
    alice_list = client.get(f"/api/bots/{bot['id']}/memories", headers=alice).json()["items"]
    bob_list = client.get(f"/api/bots/{bot['id']}/memories", headers=bob).json()["items"]
    assert [m["title"] for m in alice_list] == ["回复风格"]
    assert [m["title"] for m in bob_list] == ["语言偏好"]
    assert (
        client.patch(
            f"/api/memories/{alice_list[0]['id']}", json={"content": "hijack"}, headers=bob
        ).status_code
        == 404
    )
    assert client.delete(f"/api/memories/{alice_list[0]['id']}", headers=bob).status_code == 404


def test_memories_survive_new_topic_and_dm_reopen(client, alice, fake):
    """Long-term memories persist across /reset and even deleting & reopening a DM."""
    bot = make_bot(client, alice)
    dm = open_dm(client, alice, bot["id"])
    created = client.post(
        f"/api/chats/{dm['id']}/memories",
        json={"title": "常用框架", "content": "后端使用 FastAPI"},
        headers=alice,
    )
    assert created.status_code == 201

    send(client, alice, dm["id"], "first")
    settle(client)
    assert client.post(f"/api/chats/{dm['id']}/reset", json={}, headers=alice).status_code == 204

    send(client, alice, dm["id"], "second")
    settle(client)
    req = fake.calls[-1]
    assert req.resume is None and req.history == ""
    assert "后端使用 FastAPI" in req.system_prompt

    # Delete DM and reopen: memory still persists for (alice, bot).
    assert client.delete(f"/api/chats/{dm['id']}", headers=alice).status_code == 204
    reopened = open_dm(client, alice, bot["id"])
    assert messages(client, alice, reopened["id"]) == []
    send(client, alice, reopened["id"], "hello again")
    settle(client)
    assert "后端使用 FastAPI" in fake.calls[-1].system_prompt


def test_mcp_memory_tools_upsert_update_delete_and_scope_boundary(
    client, alice, fake, inproc_mcp, monkeypatch
):
    """Tests save_memory upsert, list_memories search, update, delete, scope check and cap."""
    bot = make_bot(client, alice)
    proj = make_project(client, alice)
    group = make_group(client, alice, proj["id"], bot_ids=[bot["id"]])
    dm = open_dm(client, alice, bot["id"])

    # Create a project memory first.
    proj_mem = client.post(
        f"/api/projects/{proj['id']}/memories",
        json={"title": "发布流程", "content": "先跑测试再发版"},
        headers=alice,
    ).json()

    # In DM: save, upsert by same title, list, search, update, delete.
    out1 = _mcp_call(
        client,
        alice,
        dm["id"],
        "save_memory",
        {"title": "代码规范", "content": "使用 ruff 检查", "category": "工作习惯"},
    )
    assert "已保存到个人记忆" in out1

    out2 = _mcp_call(
        client,
        alice,
        dm["id"],
        "save_memory",
        {"title": "代码规范", "content": "使用 ruff 和 pytest 检查"},
    )
    assert "已更新同名个人记忆" in out2
    items = client.get(f"/api/chats/{dm['id']}/memories", headers=alice).json()["items"]
    assert len(items) == 1 and "pytest" in items[0]["content"]
    mid = items[0]["id"]

    listed = _mcp_call(client, alice, dm["id"], "list_memories", {"query": "pytest"})
    assert "代码规范" in listed
    missed = _mcp_call(client, alice, dm["id"], "list_memories", {"query": "不存在的词"})
    assert "没有匹配" in missed

    # Cross-scope update/delete from DM targeting the project memory must fail.
    bad_upd = _mcp_call(
        client,
        alice,
        dm["id"],
        "update_memory",
        {"memory_id": proj_mem["id"], "content": "越权修改"},
    )
    assert "没有记忆" in bad_upd
    bad_del = _mcp_call(client, alice, dm["id"], "delete_memory", {"memory_id": proj_mem["id"]})
    assert "没有记忆" in bad_del

    # Valid update and delete in DM.
    upd = _mcp_call(
        client, alice, dm["id"], "update_memory", {"memory_id": mid, "content": "已更新内容"}
    )
    assert "已更新记忆" in upd
    assert (
        client.get(f"/api/chats/{dm['id']}/memories", headers=alice).json()["items"][0]["content"]
        == "已更新内容"
    )

    # Cap check.
    monkeypatch.setattr(mem_service, "MAX_MEMORIES_PER_SCOPE", 1)
    capped = _mcp_call(
        client, alice, dm["id"], "save_memory", {"title": "第二条", "content": "超限"}
    )
    assert "上限" in capped

    deleted = _mcp_call(client, alice, dm["id"], "delete_memory", {"memory_id": mid})
    assert "已删除记忆" in deleted
    assert client.get(f"/api/chats/{dm['id']}/memories", headers=alice).json()["items"] == []
    # Project memory is still untouched.
    assert len(client.get(f"/api/chats/{group['id']}/memories", headers=alice).json()["items"]) == 1


def test_resumed_session_gets_memory_update_only_when_memories_change(client, alice, fake):
    """Resumed turns carry memory_update only after memories change, so ACP stays in sync."""
    bot = make_bot(client, alice)
    dm = open_dm(client, alice, bot["id"])

    # Turn 1 (fresh): no memory_update needed (system_prompt already has everything).
    send(client, alice, dm["id"], "turn 1")
    settle(client)
    assert fake.calls[-1].resume is None
    assert fake.calls[-1].memory_update == ""

    # Turn 2 (resumed, unchanged): still empty.
    send(client, alice, dm["id"], "turn 2")
    settle(client)
    assert fake.calls[-1].resume is not None
    assert fake.calls[-1].memory_update == ""

    # User adds a memory via Web UI.
    mem = client.post(
        f"/api/chats/{dm['id']}/memories",
        json={"title": "输出格式", "content": "表格优先"},
        headers=alice,
    ).json()

    # Turn 3 (resumed, memory changed): memory_update is populated!
    send(client, alice, dm["id"], "turn 3")
    settle(client)
    assert fake.calls[-1].resume is not None
    assert "表格优先" in fake.calls[-1].memory_update

    # Turn 4 (resumed, unchanged again): empty again.
    send(client, alice, dm["id"], "turn 4")
    settle(client)
    assert fake.calls[-1].memory_update == ""

    # Delete all memories -> Turn 5 gets a cleared notice.
    assert client.delete(f"/api/memories/{mem['id']}", headers=alice).status_code == 204
    send(client, alice, dm["id"], "turn 5")
    settle(client)
    assert "没有保存的记忆" in fake.calls[-1].memory_update


def test_background_auto_extractor_distills_after_turn_and_ignores_cross_scope(client, alice, fake):
    """After a turn finishes, the background extractor runs, applies ops and advances cursor."""
    extractor = client.app.state.memory_extractor
    extractor.debounce_seconds = 0
    seen_prompts: list[str] = []
    scripted: list[str] = []

    async def mock_complete(_state, prompt: str, _system: str = "") -> str:
        seen_prompts.append(prompt)
        return scripted.pop(0)

    extractor.complete_fn = mock_complete

    bot = make_bot(client, alice)
    proj = make_project(client, alice, name="Shop", dir="shop")
    group = make_group(client, alice, proj["id"], bot_ids=[bot["id"]])
    dm = open_dm(client, alice, bot["id"])

    # Create a DM memory so we can verify group extraction cannot mutate it.
    dm_mem = client.post(
        f"/api/chats/{dm['id']}/memories",
        json={"title": "私密偏好", "content": "保持不变"},
        headers=alice,
    ).json()

    # Turn 1 in group chat: extractor adds one project memory and tries cross-scope delete.
    scripted.append(
        json.dumps(
            {
                "ops": [
                    {
                        "action": "add",
                        "category": "项目约定",
                        "title": "包管理工具",
                        "content": "前端统一使用 pnpm",
                    },
                    {"action": "delete", "id": dm_mem["id"]},
                ]
            },
            ensure_ascii=False,
        )
    )
    send(client, alice, group["id"], "以后前端都用 pnpm 管理依赖", mentions=[bot["id"]])
    settle(client)
    _drain_memory(client)

    assert len(seen_prompts) == 1
    assert "Shop" in seen_prompts[0] and "pnpm" in seen_prompts[0]
    proj_items = client.get(f"/api/projects/{proj['id']}/memories", headers=alice).json()["items"]
    assert len(proj_items) == 1
    assert proj_items[0]["title"] == "包管理工具"
    assert proj_items[0]["source"] == "auto"
    # Cross-scope delete on DM memory was ignored.
    assert len(client.get(f"/api/chats/{dm['id']}/memories", headers=alice).json()["items"]) == 1

    # Turn 2: extractor sees existing memory in prompt and updates it.
    pid = proj_items[0]["id"]
    scripted.append(
        json.dumps(
            {
                "ops": [
                    {
                        "action": "update",
                        "id": pid,
                        "category": "项目约定",
                        "title": "包管理工具",
                        "content": "前端用 pnpm，后端用 uv",
                    }
                ]
            },
            ensure_ascii=False,
        )
    )
    send(client, alice, group["id"], "后端用 uv", mentions=[bot["id"]])
    settle(client)
    _drain_memory(client)

    assert len(seen_prompts) == 2
    assert "包管理工具" in seen_prompts[1]
    assert "以后前端都用 pnpm" not in seen_prompts[1]  # cursor skipped already-scanned messages
    updated = client.get(f"/api/projects/{proj['id']}/memories", headers=alice).json()["items"]
    assert len(updated) == 1 and "后端用 uv" in updated[0]["content"]


def test_reset_and_manual_extract_endpoint(client, alice, fake):
    """Topic reset extracts immediately (bypassing debounce), and manual extract works on demand."""
    extractor = client.app.state.memory_extractor
    # Keep a long debounce to prove /reset triggers immediate=True.
    extractor.debounce_seconds = 60.0
    calls: list[str] = []

    async def mock_complete(_state, prompt: str, _system: str = "") -> str:
        calls.append(prompt)
        if len(calls) == 1:
            return json.dumps(
                {
                    "ops": [
                        {
                            "action": "add",
                            "category": "个人背景",
                            "title": "时区",
                            "content": "用户在上海（Asia/Shanghai）",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        return json.dumps({"ops": []})

    extractor.complete_fn = mock_complete

    bot = make_bot(client, alice)
    dm = open_dm(client, alice, bot["id"])
    send(client, alice, dm["id"], "我在上海办公")
    settle(client)
    assert calls == []  # still waiting on 60s debounce

    # Reset immediately wakes the extractor!
    assert client.post(f"/api/chats/{dm['id']}/reset", json={}, headers=alice).status_code == 204
    _drain_memory(client)
    assert len(calls) == 1
    items = client.get(f"/api/chats/{dm['id']}/memories", headers=alice).json()["items"]
    assert [m["title"] for m in items] == ["时区"]

    # Manual extract when cursor is already caught up falls back to recent messages.
    resp = client.post(f"/api/chats/{dm['id']}/memories/extract", headers=alice)
    assert resp.status_code == 200, resp.text
    assert resp.json()["added"] == 0
    assert len(calls) == 2
    with client.app.state.session_factory() as session:
        chat = session.get(Chat, dm["id"])
        assert chat.memory_cursor > 0
        assert session.query(Memory).count() == 1


def test_manual_extract_reports_unavailable_without_tool_harness(client, alice, fake):
    """Manual extract returns 422 when the 后台助手 harness is unavailable."""
    bot = make_bot(client, alice)
    dm = open_dm(client, alice, bot["id"])
    send(client, alice, dm["id"], "hello")
    settle(client)
    resp = client.post(f"/api/chats/{dm['id']}/memories/extract", headers=alice)
    assert resp.status_code == 422 and resp.json()["detail"] == "memory_unavailable"


def test_manual_crud_endpoints_and_validation(client, alice, fake):
    """Tests HTTP create, edit, delete and blank validation for memories."""
    bot = make_bot(client, alice)
    proj = make_project(client, alice)

    # Blank title/content rejected.
    bad = client.post(
        f"/api/projects/{proj['id']}/memories",
        json={"title": "   ", "content": "x"},
        headers=alice,
    )
    assert bad.status_code == 422

    # Create, patch, delete a project memory.
    created = client.post(
        f"/api/projects/{proj['id']}/memories",
        json={"title": "接口前缀", "content": "所有路由以 /api 开头", "category": "项目约定"},
        headers=alice,
    )
    assert created.status_code == 201
    mid = created.json()["id"]
    assert created.json()["source"] == "manual"
    assert created.json()["created_by_name"] == "Alice"

    patched = client.patch(
        f"/api/memories/{mid}",
        json={"title": "API 规范", "content": "统一使用 REST + JSON"},
        headers=alice,
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "API 规范"
    assert patched.json()["content"] == "统一使用 REST + JSON"

    assert client.delete(f"/api/memories/{mid}", headers=alice).status_code == 204
    assert client.delete(f"/api/memories/{mid}", headers=alice).status_code == 404

    # Create & list a personal bot memory directly via /api/bots/{id}/memories.
    dm_mem = client.post(
        f"/api/bots/{bot['id']}/memories",
        json={"title": "语言", "content": "默认中文", "category": "用户偏好"},
        headers=alice,
    )
    assert dm_mem.status_code == 201
    listed = client.get(f"/api/bots/{bot['id']}/memories", headers=alice).json()
    assert listed["scope"] == "bot"
    assert [m["title"] for m in listed["items"]] == ["语言"]


async def test_acp_driver_prepends_memory_update_on_resumed_session(tmp_path):
    """ACP driver wraps memory_update into resumed prompts without resending full instructions."""
    fake_acp = Path(__file__).parent / "fakes" / "fake_acp.py"
    drv = AcpDriver(
        "t",
        "T",
        f"{sys.executable} {fake_acp}",
        env={"FAKE_LOAD_SESSION": "1", "FAKE_REPORT_MEM": "1"},
    )

    async def allow(_req):
        return True

    req = TurnRequest(
        "next step",
        str(tmp_path),
        system_prompt="full persona",
        resume="s-1",
        memory_update="项目级记忆已更新：新增一条规则",
    )
    events = [e async for e in drv.run(req, allow, TurnControl())]
    assert isinstance(events[-1], TurnDone)
    assert "has_instr=False" in events[-1].text
    assert "has_mem=True" in events[-1].text


def test_auto_extractor_skips_trivial_acks_and_caps_new_adds(client, alice, fake):
    """Pure acknowledgements skip the LLM call, and one auto batch adds at most 2 new memories."""
    extractor = client.app.state.memory_extractor
    extractor.debounce_seconds = 0
    calls: list[str] = []

    async def mock_complete(_state, prompt: str, _system: str = "") -> str:
        calls.append(prompt)
        return json.dumps(
            {
                "ops": [
                    {"action": "add", "category": "项目约定", "title": "规则 A", "content": "A"},
                    {"action": "add", "category": "项目约定", "title": "规则 B", "content": "B"},
                    {"action": "add", "category": "项目约定", "title": "规则 C", "content": "C"},
                ]
            },
            ensure_ascii=False,
        )

    extractor.complete_fn = mock_complete

    bot = make_bot(client, alice)
    proj = make_project(client, alice, name="Core", dir="core")
    group = make_group(client, alice, proj["id"], bot_ids=[bot["id"]])

    # Pure acknowledgement turns should not invoke the extractor LLM at all.
    send(client, alice, group["id"], "好的，谢谢！", mentions=[bot["id"]])
    settle(client)
    _drain_memory(client)
    assert calls == []

    # Substantive turn triggers extraction, but brand-new adds are capped at 2.
    send(client, alice, group["id"], "以后发版必须走 CI 并保留变更日志", mentions=[bot["id"]])
    settle(client)
    _drain_memory(client)
    assert len(calls) == 1
    items = client.get(f"/api/projects/{proj['id']}/memories", headers=alice).json()["items"]
    assert sorted(m["title"] for m in items) == ["规则 A", "规则 B"]
