from pathlib import Path

from helpers import make_bot, messages, send, settle


def make_project(client, headers, name="shop", **kw):
    resp = client.post("/api/projects", json={"name": name, **kw}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def make_group(client, headers, project_id, **kw):
    resp = client.post(
        "/api/chats", json={"kind": "group", "project_id": project_id, **kw}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_quick_create_project_with_git(client, alice, tmp_path):
    project = make_project(client, alice, description="网店")
    root = Path(project["path"])
    assert root == (tmp_path / "projects" / "shop").resolve()
    assert (root / ".git").exists()
    assert [r["name"] for r in project["repos"]] == ["shop"]
    assert project["repos"][0]["is_git"]

    resp = client.post("/api/projects", json={"name": "shop"}, headers=alice)
    assert resp.status_code == 409
    resp = client.post("/api/projects", json={"name": "../evil"}, headers=alice)
    assert resp.json()["detail"] == "invalid_name"


def test_repos_add_and_path_rules(client, alice, bob, tmp_path):
    project = make_project(client, alice)
    pid = project["id"]
    resp = client.post(f"/api/projects/{pid}/repos", json={"name": "web"}, headers=alice)
    assert resp.status_code == 201 and resp.json()["is_git"]
    assert (Path(project["path"]) / "web" / ".git").exists()

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    # Admin (alice, first user) may attach any existing directory.
    resp = client.post(
        f"/api/projects/{pid}/repos", json={"name": "ext", "path": str(outside)}, headers=alice
    )
    assert resp.status_code == 201
    # Non-admins are confined to their project directory.
    other = make_project(client, bob, name="bobs")
    resp = client.post(
        f"/api/projects/{other['id']}/repos",
        json={"name": "ext", "path": str(outside)},
        headers=bob,
    )
    assert resp.status_code == 403 and resp.json()["detail"] == "path_not_allowed"
    resp = client.post("/api/projects", json={"name": "adopt", "path": str(outside)}, headers=bob)
    assert resp.status_code == 403

    # Bob cannot see or modify Alice's project.
    assert client.get(f"/api/projects/{pid}", headers=bob).status_code == 404
    assert [p["name"] for p in client.get("/api/projects", headers=bob).json()] == ["bobs"]

    repo_id = client.get(f"/api/projects/{pid}", headers=alice).json()["repos"][1]["id"]
    assert client.delete(f"/api/projects/{pid}/repos/{repo_id}", headers=alice).status_code == 204
    assert len(client.get(f"/api/projects/{pid}", headers=alice).json()["repos"]) == 2


def test_group_mentions_bindings_and_cwd(client, alice, bob, fake):
    project = make_project(client, alice)
    pid = project["id"]
    web = client.post(f"/api/projects/{pid}/repos", json={"name": "web"}, headers=alice).json()
    coder = make_bot(client, alice, name="Coder")
    writer = make_bot(client, alice, name="Writer")
    group = make_group(
        client,
        alice,
        pid,
        title="网店开发",
        bot_ids=[coder["id"], writer["id"]],
        emails=["bob@x.com"],
    )
    gid = group["id"]
    assert group["kind"] == "group" and group["title"] == "网店开发"
    assert {m["name"] for m in group["members"]} == {"Alice", "Bob", "Coder", "Writer"}

    # Bob now reaches the project through the group.
    assert client.get(f"/api/projects/{pid}", headers=bob).status_code == 200
    assert pid in [p["id"] for p in client.get("/api/projects", headers=bob).json()]

    # Bind Coder to the web repo plus a project env var.
    var = client.post(
        "/api/env-vars",
        json={"name": "SHOP_ENV", "value": "staging", "project_id": pid},
        headers=alice,
    ).json()
    member = next(m for m in group["members"] if m["bot_id"] == coder["id"])
    resp = client.put(
        f"/api/chats/{gid}/members/{member['id']}/binding",
        json={"repo_ids": [web["id"]], "env_var_ids": [var["id"]]},
        headers=alice,
    )
    assert resp.status_code == 200, resp.text
    # Bob may not attach Alice's variables.
    bob_try = client.put(
        f"/api/chats/{gid}/members/{member['id']}/binding",
        json={"repo_ids": [], "env_var_ids": [var["id"], 999]},
        headers=bob,
    )
    assert bob_try.status_code == 404

    # Unmentioned messages wake nobody; @Coder wakes only Coder.
    send(client, bob, gid, "大家好")
    settle(client)
    assert fake.calls == []
    send(client, bob, gid, "@Coder 写首页")
    settle(client)
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call.cwd == web["path"]
    assert call.env["SHOP_ENV"] == "staging"
    assert call.prompt.endswith("Bob: @Coder 写首页")
    assert "Bob: 大家好" in call.prompt
    assert "网店开发" in call.system_prompt

    # @所有人 wakes both bots; Writer's cwd is the project root (no repo bound).
    send(client, alice, gid, "@所有人 汇报进度")
    settle(client)
    by_cwd = {c.cwd for c in fake.calls[1:]}
    assert by_cwd == {web["path"], project["path"]}
    contents = [m["content"] for m in messages(client, alice, gid)]
    assert contents[0].startswith("Alice 创建了群聊")


def test_group_membership_changes(client, alice, bob, fake):
    project = make_project(client, alice)
    group = make_group(client, alice, project["id"])
    gid = group["id"]
    assert group["title"] == "shop"
    assert client.get(f"/api/chats/{gid}", headers=bob).status_code == 404

    resp = client.post(f"/api/chats/{gid}/members", json={"email": "BOB@x.com"}, headers=alice)
    assert resp.status_code == 201
    assert (
        client.post(
            f"/api/chats/{gid}/members", json={"email": "bob@x.com"}, headers=alice
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/chats/{gid}/members", json={"email": "nobody@x.com"}, headers=alice
        ).status_code
        == 404
    )

    # Bob's private bot cannot be added by Alice.
    bobs_bot = make_bot(client, bob, name="Secret")
    assert (
        client.post(
            f"/api/chats/{gid}/members", json={"bot_id": bobs_bot["id"]}, headers=alice
        ).status_code
        == 404
    )
    resp = client.post(f"/api/chats/{gid}/members", json={"bot_id": bobs_bot["id"]}, headers=bob)
    assert resp.status_code == 201
    bot_member = next(m for m in resp.json()["members"] if m["bot_id"] == bobs_bot["id"])
    bob_member = next(
        m for m in resp.json()["members"] if m["user_id"] is not None and m["name"] == "Bob"
    )

    assert (
        client.patch(f"/api/chats/{gid}", json={"title": "新名字"}, headers=bob).status_code == 200
    )
    # Bob cannot delete the group, but can leave it.
    assert client.delete(f"/api/chats/{gid}", headers=bob).status_code == 403
    alice_member = next(m for m in resp.json()["members"] if m["name"] == "Alice")
    assert (
        client.delete(f"/api/chats/{gid}/members/{alice_member['id']}", headers=bob).status_code
        == 403
    )
    # Alice (creator) removes Bob's bot; Bob leaves.
    assert (
        client.delete(f"/api/chats/{gid}/members/{bot_member['id']}", headers=alice).status_code
        == 204
    )
    assert (
        client.delete(f"/api/chats/{gid}/members/{bob_member['id']}", headers=bob).status_code
        == 204
    )
    assert client.get(f"/api/chats/{gid}", headers=bob).status_code == 404
    texts = [m["content"] for m in messages(client, alice, gid)]
    assert "Bob 退出了群聊" in texts and "Alice 将 Secret 移出了群聊" in texts

    resp = client.post("/api/chats", json={"kind": "group"}, headers=alice)
    assert resp.json()["detail"] == "project_required"
    # DM-only endpoints reject groups and vice versa.
    dm = client.post("/api/chats", json={"bot_id": bobs_bot["id"]}, headers=bob).json()
    assert (
        client.post(
            f"/api/chats/{dm['id']}/members", json={"email": "alice@x.com"}, headers=bob
        ).json()["detail"]
        == "not_a_group"
    )


def test_delete_project_keeps_files(client, alice):
    project = make_project(client, alice)
    assert client.delete(f"/api/projects/{project['id']}", headers=alice).status_code == 204
    assert Path(project["path"]).exists()
    assert client.get("/api/projects", headers=alice).json() == []


def _calls_of(fake, name):
    return [c for c in fake.calls if f"你是「{name}」" in c.system_prompt]


def test_bots_woken_together_work_in_parallel_and_see_each_other(client, alice, fake):
    import time

    pid = make_project(client, alice)["id"]
    a = make_bot(client, alice, name="Alpha")
    b = make_bot(client, alice, name="Beta")
    gid = make_group(client, alice, pid, bot_ids=[a["id"], b["id"]])["id"]

    started = time.monotonic()
    send(client, alice, gid, "@Alpha @Beta 各自开干\n!sleep 0.6")
    settle(client)
    assert time.monotonic() - started < 1.15  # both ran at once, not one after the other
    assert len(_calls_of(fake, "Alpha")) == len(_calls_of(fake, "Beta")) == 1
    alpha_reply = next(m for m in messages(client, alice, gid) if m["bot_id"] == a["id"])
    assert alpha_reply["status"] == "done" and alpha_reply["content"]

    # Alpha's reply was still streaming during Beta's turn; Beta gets it now.
    send(client, alice, gid, "@Beta 看看 Alpha 说了什么")
    settle(client)
    prompt = _calls_of(fake, "Beta")[-1].prompt
    assert f"Alpha: {alpha_reply['content']}" in prompt
    assert prompt.endswith("Alice: @Beta 看看 Alpha 说了什么")

    # Handed over once only.
    send(client, alice, gid, "@Beta 再来")
    settle(client)
    assert "Alpha:" not in _calls_of(fake, "Beta")[-1].prompt


def test_quote_hands_the_quoted_message_to_the_bot(client, alice, bob, fake):
    pid = make_project(client, alice)["id"]
    a = make_bot(client, alice, name="Alpha")
    b = make_bot(client, alice, name="Beta")
    gid = make_group(client, alice, pid, bot_ids=[a["id"], b["id"]])["id"]

    send(client, alice, gid, "@Alpha 写一段方案")
    settle(client)
    alpha_reply = next(m for m in messages(client, alice, gid) if m["bot_id"] == a["id"])
    # Beta has already been handed Alpha's reply; the quote brings it back in full.
    send(client, alice, gid, "@Beta 先打个招呼")
    settle(client)

    msg = send(client, alice, gid, "@Beta 评审一下这个", quote_id=alpha_reply["id"])
    assert msg["meta"]["quote"] == {
        "id": alpha_reply["id"],
        "sender_name": "Alpha",
        "excerpt": alpha_reply["content"].strip(),
    }
    settle(client)
    prompt = _calls_of(fake, "Beta")[-1].prompt
    assert (
        f"[引用 Alpha 的消息]\n{alpha_reply['content'].strip()}\n[引用结束]\n@Beta 评审一下这个"
        in prompt
    )
    assert "引用" in _calls_of(fake, "Beta")[-1].system_prompt

    # Quotes must point at a finished text message of the same chat.
    other = make_group(client, alice, pid, title="其他", bot_ids=[a["id"]])["id"]
    resp = client.post(
        f"/api/chats/{other}/messages",
        json={"content": "x", "quote_id": alpha_reply["id"]},
        headers=alice,
    )
    assert resp.status_code == 422 and resp.json()["detail"] == "bad_quote"
    resp = client.post(
        f"/api/chats/{gid}/messages", json={"content": "x", "quote_id": 99999}, headers=alice
    )
    assert resp.status_code == 422
