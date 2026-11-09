"""Bots in a group working in their own git worktrees of the same repo."""

import shutil
import subprocess
from pathlib import Path

from helpers import make_bot, send, settle
from test_projects import make_group, make_project


def _git(path, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@x", *args],
        cwd=path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _commit(path, name="README.md", text="hi\n"):
    (Path(path) / name).write_text(text)
    _git(path, "add", name)
    _git(path, "commit", "-qm", f"add {name}")


def _setup(client, alice):
    project = make_project(client, alice)
    pid = project["id"]
    web = client.post(f"/api/projects/{pid}/repos", json={"name": "web"}, headers=alice).json()
    api = client.post(f"/api/projects/{pid}/repos", json={"name": "api"}, headers=alice).json()
    coder = make_bot(client, alice, name="Coder")
    tester = make_bot(client, alice, name="Tester")
    group = make_group(client, alice, pid, bot_ids=[coder["id"], tester["id"]])
    members = {m["name"]: m for m in group["members"]}
    return group["id"], web, api, members


def _bind(client, headers, gid, member, repo_ids, worktree=True):
    return client.put(
        f"/api/chats/{gid}/members/{member['id']}/binding",
        json={"repo_ids": repo_ids, "env_var_ids": [], "worktree": worktree},
        headers=headers,
    )


def test_bots_get_separate_worktrees_of_one_repo(client, alice, fake, settings):
    gid, web, _api, members = _setup(client, alice)
    _commit(web["path"])
    coder, tester = members["Coder"], members["Tester"]

    assert _bind(client, alice, gid, coder, [web["id"]]).status_code == 200
    resp = _bind(client, alice, gid, tester, [web["id"]])
    assert resp.status_code == 200, resp.text
    by_name = {m["name"]: m for m in resp.json()["members"]}
    branch = by_name["Tester"]["worktree_branch"]
    assert branch == f"team-bot/chat-{gid}-bot-{tester['bot_id']}"

    send(client, alice, gid, "@所有人 开工")
    settle(client)
    assert len(fake.calls) == 2
    cwds = {c.cwd for c in fake.calls}
    assert len(cwds) == 2 and web["path"] not in cwds
    for call in fake.calls:
        cwd = Path(call.cwd)
        assert cwd.is_relative_to(settings.home / "worktrees" / f"chat-{gid}")
        assert (cwd / "README.md").read_text() == "hi\n"
        # Commits land in the shared repo's git directory, so it must be writable.
        assert call.writable_roots == [str((Path(web["path"]) / ".git").resolve())]
        assert "独立工作区" in call.system_prompt and web["path"] in call.system_prompt

    # A commit in one worktree stays on that bot's branch.
    tester_cwd = next(c.cwd for c in fake.calls if "Tester" in c.system_prompt)
    _commit(tester_cwd, "test.txt")
    assert "test.txt" in _git(web["path"], "ls-tree", "--name-only", branch)
    assert not (Path(web["path"]) / "test.txt").exists()

    # Turning it off keeps the branch; a worktree with changes is not removed.
    coder_cwd = next(c.cwd for c in fake.calls if "Coder" in c.system_prompt)
    (Path(coder_cwd) / "wip.txt").write_text("draft")
    assert _bind(client, alice, gid, coder, [web["id"]], False).json()["detail"] == "worktree_dirty"
    (Path(coder_cwd) / "wip.txt").unlink()
    assert _bind(client, alice, gid, coder, [web["id"]], False).status_code == 200
    assert not Path(coder_cwd).exists()
    assert f"team-bot/chat-{gid}-bot-{coder['bot_id']}" in _git(web["path"], "branch")

    # Removing the bot from the group removes its clean worktree too.
    resp = client.delete(f"/api/chats/{gid}/members/{tester['id']}", headers=alice)
    assert resp.status_code == 204
    assert not Path(tester_cwd).exists()
    assert branch in _git(web["path"], "branch")


def test_several_worktrees_sit_side_by_side(client, alice, fake, settings):
    gid, web, api, members = _setup(client, alice)
    _commit(web["path"])
    _commit(api["path"])
    coder = members["Coder"]
    assert _bind(client, alice, gid, coder, [web["id"], api["id"]]).status_code == 200

    send(client, alice, gid, "@Coder 开工")
    settle(client)
    call = fake.calls[0]
    base = settings.home / "worktrees" / f"chat-{gid}" / f"bot-{coder['bot_id']}"
    assert call.cwd == str(base)
    assert {p.name for p in base.iterdir()} == {"web", "api"}
    assert str(base / "web") in call.writable_roots and str(base / "api") in call.writable_roots


def test_worktree_needs_a_committed_git_repo(client, alice, fake):
    gid, web, _api, members = _setup(client, alice)
    coder = members["Coder"]
    assert _bind(client, alice, gid, coder, []).json()["detail"] == "worktree_needs_repo"
    assert _bind(client, alice, gid, coder, [web["id"]]).json()["detail"] == "repo_no_commits"


def test_missing_worktree_is_recreated_and_failure_is_reported(client, alice, fake):
    gid, web, _api, members = _setup(client, alice)
    _commit(web["path"])
    coder = members["Coder"]
    assert _bind(client, alice, gid, coder, [web["id"]]).status_code == 200

    send(client, alice, gid, "@Coder one")
    settle(client)
    first = Path(fake.calls[0].cwd)
    _git(web["path"], "worktree", "remove", "--force", str(first))
    send(client, alice, gid, "@Coder two")
    settle(client)
    assert fake.calls[1].cwd == str(first) and first.is_dir()

    # The repo stops being a git repository: the turn fails with a reason.
    _git(web["path"], "worktree", "remove", "--force", str(first))
    shutil.rmtree(Path(web["path"]) / ".git")
    send(client, alice, gid, "@Coder three")
    settle(client)
    assert len(fake.calls) == 2
    reply = client.get(f"/api/chats/{gid}/messages", headers=alice).json()[-1]
    assert reply["status"] == "error" and "独立工作区" in reply["meta"]["error"]
