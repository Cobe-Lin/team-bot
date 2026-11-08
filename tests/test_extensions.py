"""Skill and plugin market: imports, editing, mounting and skill-creator jobs."""

import io
import json
import tarfile
import zipfile
from pathlib import Path

from helpers import make_bot, open_dm, paste_skill, send, settle

from team_bot.extensions import store
from team_bot.extensions.service import mounted, plugin_dirs
from team_bot.models import Bot, SkillJob

SKILL_MD = "---\nname: {name}\ndescription: does things\n---\n# Body\n"


def make_zip(files: dict[str, str], top: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, text in files.items():
            zf.writestr(f"{top}{path}", text)
    return buf.getvalue()


def make_tarball(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"repo-abc123/{path}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def upload(client, headers, data: bytes, **form):
    files = {"file": ("x.zip", data, "application/zip")}
    return client.post("/api/extensions/import/upload", files=files, data=form, headers=headers)


def ext_root(client, ext_id):
    return store.extension_dir(client.app.state.settings.home, ext_id)


def test_preset_skill_creator_is_seeded_public(client, alice):
    market = client.get("/api/extensions?scope=market", headers=alice).json()
    creator = next(e for e in market if e["name"] == "skill-creator")
    assert (creator["kind"], creator["visibility"], creator["is_preset"]) == (
        "plugin",
        "public",
        True,
    )
    assert creator["can_edit"] is True  # alice is the first user, hence admin
    detail = client.get(f"/api/extensions/{creator['id']}", headers=alice).json()
    assert any(f["path"].endswith("SKILL.md") for f in detail["files"])
    url = f"/api/extensions/{creator['id']}/files/README.md"
    resp = client.put(url, json={"content": "x"}, headers=alice)
    assert resp.status_code == 403 and resp.json()["detail"] == "preset_files_readonly"


def test_upload_zip_skill_and_plugin_with_hooks(client, alice):
    resp = upload(
        client,
        alice,
        make_zip({"SKILL.md": SKILL_MD.format(name="Zip Skill"), "ref.md": "r"}, top="wrap/"),
        category="写作",
    )
    assert resp.status_code == 201, resp.text
    skill = resp.json()
    assert (skill["kind"], skill["name"], skill["category"]) == ("skill", "zip-skill", "写作")
    assert (ext_root(client, skill["id"]) / "ref.md").is_file()

    manifest = {"name": "My Plugin", "description": "p", "hooks": {"x": 1}}
    plugin = upload(
        client,
        alice,
        make_zip(
            {
                ".claude-plugin/plugin.json": json.dumps(manifest),
                "hooks/hooks.json": "{}",
                ".mcp.json": "{}",
                "skills/a/SKILL.md": SKILL_MD.format(name="a"),
            }
        ),
    ).json()
    assert plugin["kind"] == "plugin" and plugin["name"] == "my-plugin"
    assert set(plugin["notes"]) == {"hooks_removed", "has_mcp"}
    root = ext_root(client, plugin["id"])
    assert not (root / "hooks").exists()
    assert "hooks" not in json.loads((root / ".claude-plugin" / "plugin.json").read_text())


def test_upload_rejects_unsafe_or_invalid_archives(client, alice):
    evil = upload(client, alice, make_zip({"../evil.md": "x", "SKILL.md": SKILL_MD}))
    assert evil.json()["detail"] == "unsafe_path"
    assert upload(client, alice, b"not a zip").json()["detail"] == "invalid_archive"
    empty = upload(client, alice, make_zip({"readme.md": "x"}))
    assert empty.json()["detail"] == "no_skill_or_plugin"
    nameless = upload(client, alice, make_zip({"SKILL.md": "---\nname: x\n---\n"}))
    assert nameless.json()["detail"] == "skill_missing_name_or_description"


def test_github_import_subfolder(client, alice):
    seen = []

    async def fetch(owner, repo, ref):
        seen.append((owner, repo, ref))
        return make_tarball(
            {
                "README.md": "root",
                "skills/pdf/SKILL.md": SKILL_MD.format(name="pdf"),
                "skills/pdf/scripts/run.py": "print(1)",
            }
        )

    client.app.state.github_fetcher = fetch
    url = "https://github.com/acme/tools/tree/main/skills/pdf"
    resp = client.post("/api/extensions/import/github", json={"url": url}, headers=alice)
    assert resp.status_code == 201, resp.text
    ext = resp.json()
    assert (ext["name"], ext["source"], ext["source_url"]) == ("pdf", "github", url)
    assert seen == [("acme", "tools", "main")]
    assert (ext_root(client, ext["id"]) / "scripts" / "run.py").is_file()
    assert not (ext_root(client, ext["id"]) / "README.md").exists()

    bad = client.post(
        "/api/extensions/import/github", json={"url": "https://x.com/a"}, headers=alice
    )
    assert bad.json()["detail"] == "invalid_github_url"
    missing = client.post(
        "/api/extensions/import/github",
        json={"url": "https://github.com/acme/tools/tree/main/nope"},
        headers=alice,
    )
    assert missing.json()["detail"] == "github_path_not_found"


def test_paste_edit_rollback_and_files(client, alice, bob):
    skill = paste_skill(client, alice, name="notes")
    base = f"/api/extensions/{skill['id']}"
    assert client.get(base, headers=bob).status_code == 404

    new = SKILL_MD.format(name="renamed")
    out = client.put(f"{base}/files/SKILL.md", json={"content": new}, headers=alice)
    assert out.status_code == 200 and out.json()["name"] == "renamed"
    broken = client.put(f"{base}/files/SKILL.md", json={"content": "no frontmatter"}, headers=alice)
    assert broken.status_code == 422
    content = client.get(f"{base}/files/SKILL.md", headers=alice).json()["content"]
    assert content == new

    assert (
        client.put(f"{base}/files/ref/a.md", json={"content": "a"}, headers=alice).status_code
        == 200
    )
    assert client.put(f"{base}/files/../x", json={"content": "a"}, headers=alice).status_code in (
        404,
        422,
    )
    resp = client.put(f"{base}/files/a.md", json={"content": "a"}, headers=bob)
    assert resp.status_code == 404
    assert client.delete(f"{base}/files/SKILL.md", headers=alice).json()["detail"] == (
        "manifest_required"
    )
    assert client.delete(f"{base}/files/ref/a.md", headers=alice).status_code == 200

    paths = [f["path"] for f in client.get(base, headers=alice).json()["files"]]
    assert "SKILL.md" in paths and "ref/a.md" not in paths


def test_visibility_fork_download_delete(client, alice, bob):
    skill = paste_skill(client, alice, name="shared")
    base = f"/api/extensions/{skill['id']}"
    resp = client.patch(base, json={"visibility": "public", "category": "数据"}, headers=alice)
    assert resp.json()["visibility"] == "public"
    assert client.patch(base, json={"title": "x"}, headers=bob).status_code == 403
    market = client.get("/api/extensions?scope=market&kind=skill", headers=bob).json()
    assert skill["id"] in [e["id"] for e in market]
    assert "数据" in client.get("/api/extensions/categories", headers=bob).json()

    fork = client.post(f"{base}/fork", headers=bob)
    assert fork.status_code == 201
    copy = fork.json()
    assert (copy["forked_from_id"], copy["visibility"], copy["can_edit"]) == (
        skill["id"],
        "private",
        True,
    )
    mine = client.get("/api/extensions?scope=mine", headers=bob).json()
    assert [e["id"] for e in mine] == [copy["id"]]

    zipped = client.get(f"{base}/download", headers=bob)
    assert zipped.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(zipped.content)).namelist()
    assert "shared/SKILL.md" in names

    assert client.delete(base, headers=bob).status_code in (403, 404)
    assert client.delete(base, headers=alice).status_code == 204
    assert not ext_root(client, skill["id"]).exists()
    assert client.get(f"/api/extensions/{copy['id']}", headers=bob).status_code == 200


def test_bot_mounts_skills_and_plugins(client, alice, fake):
    skill = paste_skill(client, alice, name="alpha")
    plugin = upload(
        client,
        alice,
        make_zip(
            {
                ".claude-plugin/plugin.json": json.dumps({"name": "tools"}),
                "skills/beta/SKILL.md": SKILL_MD.format(name="beta"),
            }
        ),
    ).json()
    bot = make_bot(client, alice, extension_ids=[skill["id"], plugin["id"]])
    assert [e["name"] for e in bot["extensions"]] == ["alpha", "tools"]

    home = client.app.state.settings.home
    with client.app.state.session_factory() as session:
        exts = mounted(session, session.get(Bot, bot["id"]))
        dirs = plugin_dirs(home, exts)
    assert dirs[0] == str(ext_root(client, plugin["id"]))
    bundle = dirs[1]

    link = Path(bundle) / "skills" / "alpha"
    assert link.is_symlink() and (link / "SKILL.md").is_file()
    assert (Path(bundle) / ".claude-plugin" / "plugin.json").is_file()
    with client.app.state.session_factory() as session:
        assert plugin_dirs(home, mounted(session, session.get(Bot, bot["id"]))) == dirs

    out = client.patch(f"/api/bots/{bot['id']}", json={"extension_ids": []}, headers=alice)
    assert out.json()["extensions"] == []


def test_non_claude_harness_gets_skills_prompt(client, alice, fake):
    skill = paste_skill(client, alice, name="alpha", description="写周报")
    bot = make_bot(client, alice, extension_ids=[skill["id"]])
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "hi")
    settle(client)
    req = fake.calls[-1]
    assert req.plugins == []
    assert "可用 Skills" in req.system_prompt and "alpha：写周报" in req.system_prompt


def use_fake_tool_harness(client, headers):
    body = {"tool_harness": "fake", "tool_model": None}
    assert client.put("/api/admin/settings", json=body, headers=headers).status_code == 200


def run_job(client, headers, prompt):
    resp = client.post("/api/skill-jobs", json={"prompt": prompt}, headers=headers)
    assert resp.status_code == 201, resp.text
    job = resp.json()
    client.portal.call(client.app.state.skill_jobs.wait, job["id"])
    return client.get(f"/api/skill-jobs/{job['id']}", headers=headers).json()


def test_skill_job_drafts_edits_and_accepts(client, alice, bob, fake):
    use_fake_tool_harness(client, alice)
    body = r"---\nname: weekly\ndescription: 写周报\n---\n# 周报"
    job = run_job(client, alice, f"写周报的 skill\n!file weekly/SKILL.md {body}\n!write /etc/x")
    assert job["status"] == "done", job
    assert [f["path"] for f in job["files"]] == ["SKILL.md"]
    req = fake.calls[-1]
    assert req.prompt.startswith("需求：\n") and "skill-creator" in req.system_prompt

    base = f"/api/skill-jobs/{job['id']}"
    assert client.get(base, headers=bob).status_code == 404
    text = client.get(f"{base}/files/SKILL.md", headers=alice).json()["content"]
    assert "weekly" in text
    edited = text.replace("# 周报", "# 周报 v2")
    assert (
        client.put(f"{base}/files/SKILL.md", json={"content": edited}, headers=alice).status_code
        == 200
    )

    ext = client.post(f"{base}/accept", json={"category": "写作"}, headers=alice)
    assert ext.status_code == 201, ext.text
    ext = ext.json()
    assert (ext["name"], ext["source"], ext["category"]) == ("weekly", "created", "写作")
    assert "v2" in (ext_root(client, ext["id"]) / "SKILL.md").read_text()
    accepted = client.get(base, headers=alice).json()
    assert (accepted["status"], accepted["extension_id"]) == ("accepted", ext["id"])
    assert client.post(f"{base}/accept", json={}, headers=alice).status_code == 409

    assert client.delete(base, headers=alice).status_code == 204
    assert client.get(base, headers=alice).status_code == 404


def test_skill_job_failures_and_sandbox(client, alice, fake):
    use_fake_tool_harness(client, alice)
    failed = run_job(client, alice, "随便聊聊")
    assert failed["status"] == "failed" and "没有生成 SKILL.md" in failed["error"]
    assert (
        client.get(f"/api/skill-jobs/{failed['id']}/files/SKILL.md", headers=alice).status_code
        == 409
    )

    escaped = run_job(client, alice, r"!file ../../evil/SKILL.md ---\nname: e\ndescription: d\n---")
    assert escaped["status"] == "failed"
    assert not (client.app.state.settings.home / "evil").exists()

    shell = run_job(client, alice, "!sh rm -rf /")
    assert "[sh denied]" in shell["log"] or shell["status"] == "failed"


def test_skill_job_recover_marks_stale_jobs_failed(client, alice):
    with client.app.state.session_factory() as session:
        session.add(SkillJob(owner_id=1, prompt="x", status="running"))
        session.commit()
        client.app.state.skill_jobs.recover(session)
        job = session.query(SkillJob).one()
        assert (job.status, job.error) == ("failed", "服务重启中断")


def write_skill(folder: Path, name: str, **extra: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(SKILL_MD.format(name=name))
    for rel, text in extra.items():
        (folder / rel).write_text(text)


def test_local_framework_scan_and_import(client, alice, bob, tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    shared = tmp_path / "shared" / "linked"
    write_skill(shared, "linked", **{"ref.md": "via symlink"})
    (home / ".claude" / "skills").mkdir(parents=True)
    (home / ".claude" / "skills" / "linked").symlink_to(shared)
    write_skill(home / ".claude" / "skills" / "_backup", "hidden")
    (home / ".claude" / "skills" / "broken").mkdir()
    write_skill(home / ".codex" / "skills" / "codex-one", "codex-one")
    write_skill(home / ".agents" / "skills" / "agent-one", "agent-one")
    write_skill(home / ".config" / "opencode" / "skills" / "oc-one", "oc-one")
    plugin = home / ".claude" / "plugins" / "cache" / "mkt" / "tools" / "1.0"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "tools", "description": "d", "hooks": {"a": 1}})
    )
    (plugin / "hooks").mkdir()
    index = {"version": 2, "plugins": {"tools@mkt": [{"installPath": str(plugin)}]}}
    (home / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(index))

    assert client.get("/api/extensions/local", headers=bob).status_code == 403
    items = client.get("/api/extensions/local", headers=alice).json()
    keys = [(i["source"], i["kind"], i["name"]) for i in items]
    assert keys == [
        ("claude", "plugin", "tools"),
        ("claude", "skill", "linked"),
        ("codex", "skill", "agent-one"),
        ("codex", "skill", "codex-one"),
        ("opencode", "skill", "oc-one"),
    ]
    assert items[0]["source_label"] == "Claude Code" and items[0]["imported_id"] is None

    body = {"source": "claude", "kind": "skill", "name": "linked", "category": "本机"}
    resp = client.post("/api/extensions/import/local", json=body, headers=alice)
    assert resp.status_code == 201, resp.text
    ext = resp.json()
    assert (ext["source"], ext["source_url"]) == ("local", "local:claude/skill/linked")
    root = ext_root(client, ext["id"])
    assert (root / "ref.md").read_text() == "via symlink" and not (root / "ref.md").is_symlink()

    body = {"source": "claude", "kind": "plugin", "name": "tools"}
    plug = client.post("/api/extensions/import/local", json=body, headers=alice).json()
    assert plug["notes"] == ["hooks_removed"]

    items = client.get("/api/extensions/local", headers=alice).json()
    assert {i["name"]: i["imported_id"] for i in items}["linked"] == ext["id"]
    body = {"source": "claude", "kind": "skill", "name": "../etc"}
    resp = client.post("/api/extensions/import/local", json=body, headers=alice)
    assert resp.status_code == 422 and resp.json()["detail"] == "local_not_found"
