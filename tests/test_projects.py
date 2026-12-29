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
    resp = client.post("/api/projects", json={"name": "../evil", "dir": "../evil"}, headers=alice)
    assert resp.json()["detail"] == "invalid_name"
    # A display name that is not directory-safe needs an explicit dir.
    resp = client.post("/api/projects", json={"name": "网店 二期"}, headers=alice)
    assert resp.json()["detail"] == "dir_required"


def test_project_name_and_dir_are_separate(client, alice, bob, tmp_path):
    project = make_project(client, alice, name="网店 二期", dir="shop2")
    assert project["name"] == "网店 二期"
    assert Path(project["path"]) == (tmp_path / "projects" / "shop2").resolve()
    # Directories are unique across users; names only per owner.
    resp = client.post("/api/projects", json={"name": "x", "dir": "shop2"}, headers=bob)
    assert resp.status_code == 409 and resp.json()["detail"] == "dir_exists"
    make_project(client, bob, name="网店 二期", dir="bob-shop")

    pid = project["id"]
    resp = client.patch(f"/api/projects/{pid}", json={"name": "网店三期"}, headers=alice)
    assert resp.status_code == 200 and resp.json()["name"] == "网店三期"
    assert resp.json()["path"] == project["path"]


def _fake_clone(calls):
    async def clone(url, dest):
        calls.append(url)
        if "broken" in url:
            raise RuntimeError("fatal: repository not found")
        (dest / ".git").mkdir(parents=True)

    return clone


def test_create_project_with_several_repos(client, alice, tmp_path):
    calls = []
    client.app.state.cloner.clone = _fake_clone(calls)
    project = make_project(
        client,
        alice,
        name="商城",
        dir="mall",
        repos=[
            {"url": "https://github.com/acme/web-app.git"},
            {"url": "git@github.com:acme/api.git", "name": "backend"},
            {"name": "docs"},
        ],
    )
    root = Path(project["path"])
    assert not (root / ".git").exists()
    repos = {r["name"]: r for r in project["repos"]}
    assert set(repos) == {"web-app", "backend", "docs"}
    assert repos["web-app"]["status"] == "cloning"
    assert repos["docs"]["status"] == "ready" and repos["docs"]["is_git"]

    client.portal.call(client.app.state.cloner.drain)
    repos = {
        r["name"]: r
        for r in client.get(f"/api/projects/{project['id']}", headers=alice).json()["repos"]
    }
    assert repos["web-app"]["status"] == "ready" and repos["web-app"]["is_git"]
    assert repos["backend"]["url"] == "git@github.com:acme/api.git"
    assert (root / "backend" / ".git").exists()
    assert sorted(calls) == ["git@github.com:acme/api.git", "https://github.com/acme/web-app.git"]
    assert not [p for p in root.iterdir() if p.name.startswith(".team-bot-clone")]


def test_bad_repo_leaves_no_project(client, alice, tmp_path):
    for repos, code in [
        ([{"url": "https://user:token@github.com/a/b.git"}], "repo_url_has_secret"),
        ([{"url": "ext::sh -c touch% /tmp/x"}], "invalid_repo_url"),
        ([{"url": "file:///etc"}], "invalid_repo_url"),
        ([{"url": "/srv/code"}], "invalid_repo_url"),
        ([{"url": "--upload-pack=x"}], "invalid_repo_url"),
        ([{"name": "a"}, {"url": "https://x.com/o/a.git"}], "duplicate_repo"),
        ([{}], "repo_name_required"),
    ]:
        resp = client.post(
            "/api/projects", json={"name": "p", "dir": "p", "repos": repos}, headers=alice
        )
        assert resp.status_code in (409, 422) and resp.json()["detail"] == code, (repos, resp.text)
    assert not (tmp_path / "projects" / "p").exists()
    assert client.get("/api/projects", headers=alice).json() == []


def test_clone_failure_and_retry(client, alice):
    calls = []
    client.app.state.cloner.clone = _fake_clone(calls)
    project = make_project(client, alice)
    pid = project["id"]
    resp = client.post(
        f"/api/projects/{pid}/repos", json={"url": "https://example.com/broken.git"}, headers=alice
    )
    assert resp.status_code == 201 and resp.json()["status"] == "cloning"
    rid = resp.json()["id"]
    client.portal.call(client.app.state.cloner.drain)
    repo = next(
        r
        for r in client.get(f"/api/projects/{pid}", headers=alice).json()["repos"]
        if r["id"] == rid
    )
    assert repo["status"] == "failed" and "not found" in repo["error"]
    assert not Path(repo["path"]).exists()

    other = project["repos"][0]["id"]
    resp = client.post(f"/api/projects/{pid}/repos/{other}/clone", headers=alice)
    assert resp.status_code == 409

    async def ok(url, dest):
        (dest / ".git").mkdir(parents=True)

    client.app.state.cloner.clone = ok
    resp = client.post(f"/api/projects/{pid}/repos/{rid}/clone", headers=alice)
    assert resp.status_code == 200 and resp.json()["status"] == "cloning"
    client.portal.call(client.app.state.cloner.drain)
    repo = next(
        r
        for r in client.get(f"/api/projects/{pid}", headers=alice).json()["repos"]
        if r["id"] == rid
    )
    assert repo["status"] == "ready" and repo["error"] is None and repo["is_git"]


def test_recover_marks_interrupted_clones_failed(client, alice):
    from team_bot.models import Repo

    project = make_project(client, alice)
    state = client.app.state
    with state.session_factory() as session:
        repo = Repo(
            project_id=project["id"],
            name="half",
            path=str(Path(project["path"]) / "half"),
            url="https://x.com/o/half.git",
            status="cloning",
        )
        session.add(repo)
        session.commit()
        staging = Path(project["path"]) / f".team-bot-clone-{repo.id}"
        staging.mkdir()
        state.cloner.recover(session)
        session.refresh(repo)
        assert repo.status == "failed" and repo.error
    assert not staging.exists()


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


def test_group_members_can_be_picked_from_the_user_directory(client, mailer, alice, bob):
    assert client.get("/api/users").status_code == 401
    carol = client.post(
        "/api/auth/register",
        json={"email": "carol@x.com", "password": "password1", "display_name": "Carol"},
    )
    users = client.get("/api/users", headers=alice).json()
    names = [u["display_name"] for u in users]
    assert "Alice" in names and "Bob" in names
    assert carol.json()["verification_required"]
    assert "Carol" not in names
    assert set(users[0]) == {"id", "email", "display_name"}
    bob_id = next(u["id"] for u in users if u["email"] == "bob@x.com")

    project = make_project(client, alice)
    chat = make_group(client, alice, project["id"], user_ids=[bob_id, bob_id])
    assert [m["user_id"] for m in chat["members"] if m["user_id"]].count(bob_id) == 1
    assert client.get(f"/api/chats/{chat['id']}", headers=bob).status_code == 200

    other = make_group(client, alice, project["id"], title="two")
    url = f"/api/chats/{other['id']}/members"
    assert client.post(url, json={"user_id": 9999}, headers=alice).status_code == 404
    assert client.post(url, json={"user_id": bob_id}, headers=alice).status_code == 201
    resp = client.post(url, json={"user_id": bob_id}, headers=alice)
    assert resp.status_code == 409
    assert client.get(f"/api/chats/{other['id']}", headers=bob).status_code == 200
    resp = client.post(
        "/api/chats",
        json={"kind": "group", "project_id": project["id"], "user_ids": [9999]},
        headers=alice,
    )
    assert resp.status_code == 404


def test_ssh_key_read_generate_and_host_test(client, alice, tmp_path, monkeypatch):
    import stat

    from team_bot.projects import ssh_key

    fake_ssh = tmp_path / "ssh"
    monkeypatch.setattr(
        ssh_key, "ssh_dir", lambda base=None: base if base is not None else fake_ssh
    )

    # Initially no key exists.
    resp = client.get("/api/projects/ssh-key", headers=alice)
    assert resp.status_code == 200
    assert resp.json() == {
        "exists": False,
        "key_type": None,
        "public_key": None,
        "fingerprint": None,
    }

    # Generating creates id_ed25519 (0600) + .pub and never exposes the private key.
    created = client.post("/api/projects/ssh-key", headers=alice)
    assert created.status_code == 200, created.text
    data = created.json()
    assert data["exists"] is True
    assert data["key_type"] == "ssh-ed25519"
    assert data["public_key"].startswith("ssh-ed25519 ")
    assert data["fingerprint"].startswith("SHA256:")
    assert "PRIVATE KEY" not in created.text
    priv = fake_ssh / "id_ed25519"
    assert stat.S_IMODE(priv.stat().st_mode) == 0o600
    priv_bytes = priv.read_bytes()

    # Re-calling POST is idempotent and does not overwrite the existing keypair.
    again = client.post("/api/projects/ssh-key", headers=alice).json()
    assert again == data
    assert priv.read_bytes() == priv_bytes

    # Host parsing and validation reject option injection and invalid hosts.
    assert ssh_key.parse_ssh_host("git@gitee.com:switchbot/onero-rua.git") == ("gitee.com", None)
    assert ssh_key.parse_ssh_host("ssh://git@git.example.com:2222/org/repo.git") == (
        "git.example.com",
        2222,
    )
    assert ssh_key.parse_ssh_host("https://github.com/org/repo.git") == ("github.com", None)
    for bad in ("-oProxyCommand=id", "gitee.com evil", "gitee.com:99999", "https://"):
        bad_resp = client.post("/api/projects/ssh-key/test", json={"host": bad}, headers=alice)
        assert bad_resp.status_code == 422, (bad, bad_resp.text)

    # Output classification handles Gitee/GitHub exit-1 success (stripping ANSI) and failures.
    ok, msg = ssh_key._classify_ssh_output(
        1,
        "Warning: Permanently added 'gitee.com' (ED25519) to the list of known hosts.\n"
        "Hi \x1b[36;01malice(@alice)\x1b[0m! You've \x1b[32msuccessfully\x1b[0m authenticated, "
        "but GITEE.COM does not provide shell access.",
    )
    assert ok is True and "successfully authenticated" in msg and "\x1b[" not in msg
    ok_fail, msg_fail = ssh_key._classify_ssh_output(
        255, "git@gitee.com: Permission denied (publickey)."
    )
    assert ok_fail is False and "Permission denied" in msg_fail

    # Test route delegates to test_ssh_host.
    async def fake_test(raw):
        host, _ = ssh_key.parse_ssh_host(raw)
        return True, host, "Hi alice! You've successfully authenticated"

    from team_bot.projects import routes as proj_routes

    monkeypatch.setattr(proj_routes, "test_ssh_host", fake_test)
    tested = client.post(
        "/api/projects/ssh-key/test",
        json={"host": "git@gitee.com:switchbot/onero-rua.git"},
        headers=alice,
    )
    assert tested.status_code == 200
    assert tested.json() == {
        "ok": True,
        "host": "gitee.com",
        "message": "Hi alice! You've successfully authenticated",
    }


def test_clone_progress_parsing_and_shallow_clone(client, alice):
    import asyncio

    from team_bot.projects.clone import parse_clone_progress

    assert parse_clone_progress("remote: Enumerating objects: 1234, done.") == (
        "枚举对象",
        None,
        "1234",
    )
    assert parse_clone_progress(
        "Receiving objects:  42% (5184/12345), 117.20 MiB | 1.12 MiB/s"
    ) == ("下载对象", 42, "5184/12345 · 117.20 MiB | 1.12 MiB/s")
    assert parse_clone_progress("Resolving deltas: 100% (800/800), done.") == (
        "解析增量",
        100,
        "800/800",
    )
    assert parse_clone_progress("Cloning into 'repo'...") is None

    seen_shallow: list[bool] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_clone(url, dest, *, shallow=False, on_progress=None):
        seen_shallow.append(shallow)
        if on_progress:
            on_progress("下载对象", 42, "5184/12345 · 117 MiB | 1.1 MiB/s")
        started.set()
        await release.wait()
        if "fail" in url:
            raise RuntimeError("clone 超过 15 分钟，已中止")
        (dest / ".git").mkdir(parents=True)

    client.app.state.cloner.clone = slow_clone
    project = make_project(client, alice)
    pid = project["id"]
    resp = client.post(
        f"/api/projects/{pid}/repos",
        json={"url": "https://example.com/fail-big.git", "shallow": False},
        headers=alice,
    )
    assert resp.status_code == 201
    rid = resp.json()["id"]
    client.portal.call(started.wait)

    # While cloning, GET /api/projects/{pid} exposes live clone_progress.
    live = next(
        r
        for r in client.get(f"/api/projects/{pid}", headers=alice).json()["repos"]
        if r["id"] == rid
    )
    assert live["status"] == "cloning"
    assert live["clone_progress"]["stage"] == "下载对象"
    assert live["clone_progress"]["percent"] == 42
    assert live["clone_progress"]["shallow"] is False

    # Let first clone fail, then retry with shallow=True.
    client.portal.call(release.set)
    client.portal.call(client.app.state.cloner.drain)
    failed = next(
        r
        for r in client.get(f"/api/projects/{pid}", headers=alice).json()["repos"]
        if r["id"] == rid
    )
    assert failed["status"] == "failed" and failed["clone_progress"] is None

    async def ok_shallow(url, dest, *, shallow=False, on_progress=None):
        seen_shallow.append(shallow)
        (dest / ".git").mkdir(parents=True)

    client.app.state.cloner.clone = ok_shallow
    retried = client.post(
        f"/api/projects/{pid}/repos/{rid}/clone", json={"shallow": True}, headers=alice
    )
    assert retried.status_code == 200
    assert retried.json()["clone_progress"]["shallow"] is True
    client.portal.call(client.app.state.cloner.drain)
    done = next(
        r
        for r in client.get(f"/api/projects/{pid}", headers=alice).json()["repos"]
        if r["id"] == rid
    )
    assert done["status"] == "ready" and done["clone_progress"] is None
    assert seen_shallow == [False, True]
