"""Plugin compatibility per harness, plugin discovery in repositories and the Skill Bot."""

import json
from pathlib import Path

import pytest
from helpers import make_bot, open_dm
from test_extensions import make_zip, upload
from test_presets import call, drafts, system_bot
from test_skill_sources import SHA, SKILL_MD, tarball

from team_bot.extensions import compat, sources
from team_bot.harness.acp import AcpDriver
from team_bot.harness.base import TurnRequest

AGENTS_ONLY = {
    ".claude-plugin/plugin.json": json.dumps({"name": "reviewers", "description": "r"}),
    "agents/security.md": "---\nname: security\ndescription: audits\n---\nbody",
}
PORTABLE = {
    ".claude-plugin/plugin.json": json.dumps({"name": "kit", "description": "k"}),
    "skills/a/SKILL.md": SKILL_MD.format(name="a", desc="d"),
    "commands/ship.md": "---\ndescription: ship it\n---\nShip.",
    ".mcp.json": json.dumps(
        {
            "mcpServers": {
                "db": {
                    "command": "${CLAUDE_PLUGIN_ROOT}/bin/db",
                    "args": ["--token", "${DB_TOKEN}", "${HOME}"],
                },
                "web": {"url": "https://example.com/mcp"},
            }
        }
    ),
}


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_components_decide_which_harnesses_can_mount_a_plugin(tmp_path):
    agents = write(tmp_path / "agents", AGENTS_ONLY)
    parts = compat.components(agents, "plugin")
    assert parts == {"agents": 1}
    assert compat.supported_harnesses("plugin", parts) == ["claude", "codebuddy"]
    assert compat.compatible("plugin", parts, "codebuddy")
    assert not compat.compatible("plugin", parts, "codex")

    kit = write(tmp_path / "kit", PORTABLE)
    parts = compat.components(kit, "plugin")
    assert parts == {"skills": 1, "commands": 1, "mcp_stdio": 1, "mcp_remote": 1}
    assert compat.supported_harnesses("plugin", parts) is None
    assert compat.compatible("skill", {"skills": 1}, "gemini")


def test_plugin_mcp_only_expands_the_bots_own_env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", "/home/server")
    kit = write(tmp_path / "kit", PORTABLE)
    (spec,) = compat.plugin_mcp_specs(kit, {"DB_TOKEN": "t0k"})
    assert spec.name == "db"
    assert spec.command == f"{kit}/bin/db"
    assert spec.args == ["--token", "t0k", ""]
    (cmd,) = compat.plugin_commands(kit)
    assert cmd[:2] == ("ship", "ship it")


def test_codebuddy_gets_plugins_through_plugin_dir():
    driver = AcpDriver("codebuddy", "CodeBuddy", "codebuddy --acp", plugin_flag="--plugin-dir")
    req = TurnRequest(prompt="hi", cwd="/w", plugins=["/p/one", "/p/two"])
    assert driver.command_for(req)[-4:] == ["--plugin-dir", "/p/one", "--plugin-dir", "/p/two"]


MARKET = {
    ".claude-plugin/marketplace.json": json.dumps(
        {
            "plugins": [
                {"name": "local-kit", "source": "./plugins/local-kit"},
                {
                    "name": "remote",
                    "description": "lives elsewhere",
                    "source": {
                        "source": "git-subdir",
                        "url": "https://github.com/o/r.git",
                        "path": "plugins/remote",
                        "sha": SHA,
                    },
                },
                {"name": "cmd", "source": {"source": "command"}},
            ]
        }
    ),
    "plugins/local-kit/.claude-plugin/plugin.json": json.dumps(
        {"name": "local-kit", "description": "bundled"}
    ),
    "plugins/local-kit/skills/x/SKILL.md": SKILL_MD.format(name="x", desc="d"),
    "skills/solo/SKILL.md": SKILL_MD.format(name="solo", desc="standalone"),
}


def test_scanner_offers_plugins_instead_of_their_inner_skills():
    scan = sources.scan_tarball(tarball(MARKET))
    names = {(c.kind, c.name): c for c in sources.candidates(scan)}
    assert set(names) == {("plugin", "local-kit"), ("plugin", "remote"), ("skill", "solo")}
    assert names[("plugin", "remote")].source.startswith("https://github.com/o/r/tree/")
    with pytest.raises(sources.ManySkills):
        sources.pick_folder(sources.parse_source("a/b"), scan)
    picked = sources.pick_folder(sources.parse_source("a/b@local-kit"), scan)
    assert picked == "plugins/local-kit"


def test_bots_cannot_mount_plugins_their_harness_cannot_load(client, alice):
    resp = upload(client, alice, make_zip(AGENTS_ONLY), visibility="private")
    assert resp.status_code == 201, resp.text
    plugin = resp.json()
    assert plugin["components"] == {"agents": 1}
    assert plugin["harnesses"] == ["claude", "codebuddy"]

    resp = client.post(
        "/api/bots",
        json={"name": "b", "harness": "codex", "extension_ids": [plugin["id"]]},
        headers=alice,
    )
    assert resp.status_code == 422 and "extension_incompatible" in resp.text
    bot = make_bot(client, alice, harness="claude", extension_ids=[plugin["id"]])
    # Switching engines must not leave an unusable plugin mounted.
    resp = client.patch(f"/api/bots/{bot['id']}", json={"harness": "codex"}, headers=alice)
    assert resp.status_code == 422 and "reviewers" in resp.text
    resp = client.patch(
        f"/api/bots/{bot['id']}", json={"harness": "codex", "extension_ids": []}, headers=alice
    )
    assert resp.status_code == 200, resp.text


@pytest.fixture
def skill_bot(client, alice, fake, inproc_mcp):
    bot = system_bot(client, alice, "skill_bot")
    assert bot["name"] == "Skill 助手"
    assert [e["name"] for e in bot["extensions"]] == ["skill-creator"]
    resp = client.patch(f"/api/bots/{bot['id']}", json={"harness": "fake"}, headers=alice)
    assert resp.status_code == 200, resp.text
    return open_dm(client, alice, bot["id"])


def test_skill_bot_installs_a_previewed_plugin_on_confirm(client, alice, bob, skill_bot):
    async def fetch(owner, repo, ref):
        return tarball(MARKET)

    client.app.state.github_fetcher = fetch
    chat = skill_bot["id"]
    listing = call(client, alice, chat, "preview_extension", {"source": "a/b"})
    assert "多个" in listing and "local-kit" in listing and "solo" in listing
    preview = call(client, alice, chat, "preview_extension", {"source": "a/b@local-kit"})
    assert "插件" in preview and "可用 harness：全部" in preview

    reply = call(client, alice, chat, "install_extension", {"source": "a/b@local-kit"})
    assert "已生成草稿卡片" in reply
    (card,) = drafts(client, alice, chat)
    data = card["meta"]["data"]
    assert card["meta"]["draft_type"] == "extension"
    assert (data["mode"], data["kind"], data["name"]) == ("install", "plugin", "local-kit")
    assert SHA in data["source"]

    url = f"/api/drafts/{card['id']}/confirm"
    assert client.post(url, json={}, headers=bob).status_code == 404
    resp = client.post(url, json={"visibility": "public"}, headers=alice)
    assert resp.status_code == 200, resp.text
    ext = client.get(f"/api/extensions/{resp.json()['meta']['result_id']}", headers=bob).json()
    assert (ext["name"], ext["kind"], ext["visibility"]) == ("local-kit", "plugin", "public")
    assert ext["components"] == {"skills": 1}


def test_skill_bot_creates_a_skill_from_its_workspace(client, alice, fake, skill_bot):
    chat = skill_bot["id"]
    assert "工作目录" in call(client, alice, chat, "create_extension", {"path": "/etc"})
    cwd = Path(fake.calls[-1].cwd)
    write(cwd / "my-skill", {"SKILL.md": SKILL_MD.format(name="my-skill", desc="helps")})
    write(cwd / "my-skill", {"scripts/run.sh": "echo hi"})
    reply = call(client, alice, chat, "create_extension", {"path": "my-skill"})
    assert "已生成草稿卡片" in reply
    (card,) = drafts(client, alice, chat)
    data = card["meta"]["data"]
    assert (data["mode"], data["name"], data["scripts"]) == (
        "create",
        "my-skill",
        ["scripts/run.sh"],
    )
    resp = client.post(
        f"/api/drafts/{card['id']}/confirm", json={"data": {"category": "效率"}}, headers=alice
    )
    assert resp.status_code == 200, resp.text
    ext = client.get(f"/api/extensions/{resp.json()['meta']['result_id']}", headers=alice).json()
    assert (ext["name"], ext["category"], ext["source"]) == ("my-skill", "效率", "bot")
    staged = client.app.state.settings.home / "drafts" / "extensions" / data["staged"]
    assert not staged.exists()


def test_bot_drafts_drop_plugins_the_harness_cannot_load(client, alice, fake, inproc_mcp):
    plugin = upload(client, alice, make_zip(AGENTS_ONLY), visibility="private").json()
    creator = system_bot(client, alice, "bot_creator")
    client.patch(f"/api/bots/{creator['id']}", json={"harness": "fake"}, headers=alice)
    chat = open_dm(client, alice, creator["id"])["id"]
    args = {"name": "Coder", "harness": "fake", "extension_ids": [plugin["id"]]}
    reply = call(client, alice, chat, "draft_bot", args)
    assert "已生成草稿卡片" in reply, reply
    (card,) = drafts(client, alice, chat)
    resp = client.post(f"/api/drafts/{card['id']}/confirm", json={}, headers=alice)
    assert resp.status_code == 200, resp.text
    bot = client.get(f"/api/bots/{resp.json()['meta']['result_id']}", headers=alice).json()
    assert bot["extensions"] == []
