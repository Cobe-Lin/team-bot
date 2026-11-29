import base64

import pytest
from helpers import paste_skill

from team_bot.danger.rules import BUILTIN_RULES, MatchContext, effective_rules, match_rules
from team_bot.harness.base import classify_tool
from team_bot.harness.fake import FakeDriver
from team_bot.harness.registry import HarnessRegistry

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


@pytest.fixture(autouse=True)
def fake_registry(client):
    client.app.state.harnesses = HarnessRegistry([FakeDriver()])


def make_bot(client, headers, **kw):
    body = {"name": "Coder", "harness": "fake", **kw}
    resp = client.post("/api/bots", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_create_and_owner_view(client, alice):
    bot = make_bot(client, alice, api_key="sk-1", smtp={"host": "smtp.x", "password": "pw"})
    assert bot["has_api_key"] is True
    assert bot["smtp"]["has_password"] is True
    assert "password" not in bot["smtp"]
    assert bot["avatar_url"].startswith(f"/api/bots/{bot['id']}/avatar")


def test_unknown_harness_rejected(client, alice):
    resp = client.post("/api/bots", json={"name": "x", "harness": "nope"}, headers=alice)
    assert resp.status_code == 422


def test_private_bot_hidden_and_public_view_masks(client, alice, bob):
    bot = make_bot(client, alice, api_key="sk-1")
    assert client.get(f"/api/bots/{bot['id']}", headers=bob).status_code == 404
    client.patch(f"/api/bots/{bot['id']}", json={"visibility": "public"}, headers=alice)
    other = client.get(f"/api/bots/{bot['id']}", headers=bob).json()
    assert other["has_api_key"] is None and other["env_var_ids"] is None
    assert other["can_use"] is False
    assert (
        client.patch(f"/api/bots/{bot['id']}", json={"name": "y"}, headers=bob).status_code == 403
    )


def test_patch_api_key_and_smtp(client, alice):
    bot = make_bot(client, alice, api_key="sk-1", smtp={"host": "h", "password": "pw"})
    url = f"/api/bots/{bot['id']}"
    out = client.patch(url, json={"smtp": {"host": "h2"}}, headers=alice).json()
    assert out["smtp"]["host"] == "h2" and out["smtp"]["has_password"] is True
    out = client.patch(url, json={"api_key": ""}, headers=alice).json()
    assert out["has_api_key"] is False
    out = client.patch(url, json={"smtp_clear": True}, headers=alice).json()
    assert out["smtp"] is None


def test_extensions_and_env_validation(client, alice, bob):
    skill = paste_skill(client, bob)
    resp = client.post(
        "/api/bots",
        json={"name": "b", "harness": "fake", "extension_ids": [skill["id"]]},
        headers=alice,
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "extension_not_found"
    var = client.post("/api/env-vars", json={"name": "K", "value": "v"}, headers=bob).json()
    resp = client.post(
        "/api/bots",
        json={"name": "b", "harness": "fake", "env_var_ids": [var["id"]]},
        headers=alice,
    )
    assert resp.status_code == 422
    mine = client.post("/api/env-vars", json={"name": "K", "value": "v"}, headers=alice).json()
    bot = make_bot(client, alice, env_var_ids=[mine["id"]])
    assert bot["env_var_ids"] == [mine["id"]]


def test_danger_config_validation(client, alice):
    resp = client.post(
        "/api/bots",
        json={"name": "b", "harness": "fake", "danger_config": {"disabled": ["bogus"]}},
        headers=alice,
    )
    assert resp.status_code == 422
    bot = make_bot(
        client,
        alice,
        danger_config={
            "disabled": ["git_push"],
            "extra": [{"label": "k8s", "kind": "shell", "pattern": "kubectl"}],
        },
    )
    assert bot["danger_config"]["disabled"] == ["git_push"]
    assert len(client.get("/api/bots/danger-rules", headers=alice).json()) == len(BUILTIN_RULES)


def test_market_fork_copies_private_extensions(client, alice, bob):
    skill = paste_skill(client, alice)
    bot = make_bot(client, alice, extension_ids=[skill["id"]], visibility="public", api_key="sk")
    market = client.get("/api/bots?scope=market", headers=bob).json()
    assert [b["id"] for b in market if not b["system_kind"]] == [bot["id"]]
    assert {b["system_kind"] for b in market} == {"bot_creator", "skill_bot", None}
    fork = client.post(f"/api/bots/{bot['id']}/fork", headers=bob)
    assert fork.status_code == 201
    copy = fork.json()
    assert copy["is_owner"] and copy["has_api_key"] is False
    assert copy["forked_from_id"] == bot["id"]
    assert copy["extensions"][0]["id"] != skill["id"]
    assert client.get("/api/bots?scope=mine", headers=bob).json()[0]["id"] == copy["id"]


def test_usable_scope_respects_allow_reference(client, alice, bob):
    def usable():
        bots = client.get("/api/bots?scope=usable", headers=bob).json()
        return [b["id"] for b in bots if not b["system_kind"]]

    bot = make_bot(client, alice, visibility="public")
    assert usable() == []
    client.patch(f"/api/bots/{bot['id']}", json={"allow_reference": True}, headers=alice)
    assert usable() == [bot["id"]]


def test_export_import_roundtrip(client, alice, bob):
    skill = paste_skill(client, alice, name="shared", visibility="public")
    private = paste_skill(client, alice, name="secret")
    ids = [skill["id"], private["id"]]
    bot = make_bot(client, alice, extension_ids=ids, api_key="sk-secret")
    data = client.get(f"/api/bots/{bot['id']}/export", headers=alice).json()
    assert "sk-secret" not in str(data)
    imported = client.post("/api/bots/import", json=data, headers=bob).json()
    assert imported["name"] == "Coder" and [e["name"] for e in imported["extensions"]] == ["shared"]
    bad = client.post("/api/bots/import", json={"x": 1}, headers=bob)
    assert bad.status_code == 422


def test_avatar_identicon_upload_and_generate(client, alice):
    bot = make_bot(client, alice)
    url = f"/api/bots/{bot['id']}/avatar"
    resp = client.get(url)
    assert resp.headers["content-type"].startswith("image/svg")
    up = client.post(url, files={"file": ("a.png", PNG, "image/png")}, headers=alice)
    assert up.status_code == 200 and up.json()["avatar_url"].endswith("v=1")
    assert client.get(url).content == PNG
    bad = client.post(url, files={"file": ("a.txt", b"hello", "text/plain")}, headers=alice)
    assert bad.status_code == 422

    gen = client.post(f"{url}/generate", json={}, headers=alice)
    assert gen.status_code == 400 and gen.json()["detail"] == "image_api_not_configured"
    client.put(
        "/api/admin/settings",
        json={"image_api_base": "http://img.test/v1", "image_api_key": "k"},
        headers=alice,
    )
    calls = []

    async def fake_gen(base, key, model, prompt):
        calls.append((base, key, prompt))
        return PNG

    client.app.state.image_generator = fake_gen
    assert client.post(f"{url}/apply", headers=alice).status_code == 404
    gen = client.post(f"{url}/generate", json={"hint": "cat"}, headers=alice)
    assert gen.status_code == 200, gen.text
    assert calls[0][:2] == ("http://img.test/v1", "k") and "Coder" in calls[0][2]
    assert "User request, takes priority over the above: cat" in calls[0][2]
    assert gen.json()["preview"].startswith("data:image/png;base64,")
    # Generating only previews: the current avatar stays until it is applied.
    assert client.get(f"/api/bots/{bot['id']}", headers=alice).json()["avatar_url"].endswith("v=1")
    assert client.delete(f"{url}/pending", headers=alice).status_code == 204
    assert client.post(f"{url}/apply", headers=alice).status_code == 404
    client.post(f"{url}/generate", json={}, headers=alice)
    applied = client.post(f"{url}/apply", headers=alice)
    assert applied.status_code == 200 and applied.json()["avatar_url"].endswith("v=2")
    assert client.get(url).content.startswith(b"\x89PNG")
    assert client.post(f"{url}/apply", headers=alice).status_code == 404


def test_avatar_prompt_uses_bot_details():
    from team_bot.bots.avatar import avatar_prompt

    prompt = avatar_prompt(
        "前端小王",
        "负责 React 页面开发和样式",
        skills=["frontend-design", "playwright"],
        seed="bot-1",
    )
    assert "前端小王" in prompt and "React 页面开发" in prompt
    assert "Skills: frontend-design, playwright." in prompt
    assert "User request" not in prompt
    # Same bot: stable look across regenerations; other bots: varied looks.
    assert prompt == avatar_prompt(
        "前端小王",
        "负责 React 页面开发和样式",
        skills=["frontend-design", "playwright"],
        seed="bot-1",
    )
    looks = {avatar_prompt("Bot", "same role", seed=f"bot-{i}") for i in range(20)}
    assert len(looks) > 10


def test_fit_subject_crops_a_small_figure():
    import io

    from PIL import Image, ImageDraw

    from team_bot.bots.avatar import AVATAR_SIZE, fit_subject

    img = Image.new("RGB", (1024, 1024), (235, 235, 235))
    ImageDraw.Draw(img).ellipse((420, 420, 620, 620), fill=(120, 160, 220))
    raw = io.BytesIO()
    img.save(raw, "JPEG")
    out = Image.open(io.BytesIO(fit_subject(raw.getvalue())))
    assert out.size == (AVATAR_SIZE, AVATAR_SIZE)
    # The figure (about 20% of the canvas before) now spans most of the avatar.
    row = [out.getpixel((x, AVATAR_SIZE // 2)) for x in range(AVATAR_SIZE)]
    covered = sum(1 for p in row if p[2] > p[0] + 30)
    assert covered > AVATAR_SIZE * 0.7
    assert fit_subject(b"not an image") == b"not an image"


def test_delete(client, alice):
    bot = make_bot(client, alice)
    assert client.delete(f"/api/bots/{bot['id']}", headers=alice).status_code == 204
    assert client.get(f"/api/bots/{bot['id']}", headers=alice).status_code == 404


def test_instance_settings_admin_only(client, alice, bob):
    assert client.get("/api/admin/settings", headers=bob).status_code == 403
    out = client.put("/api/admin/settings", json={"image_api_key": "leak-me"}, headers=alice).json()
    assert out["image_api_key_set"] is True and "leak-me" not in str(out)
    features = client.get("/api/admin/settings/features", headers=bob).json()
    assert features == {"ai_avatar": False, "meeting_minutes": False}
    client.put("/api/admin/settings", json={"image_api_base": "http://x"}, headers=alice)
    features = client.get("/api/admin/settings/features", headers=bob).json()
    assert features == {"ai_avatar": True, "meeting_minutes": False}
    client.put(
        "/api/admin/settings",
        json={"feishu_app_id": "cli_x", "feishu_app_secret": "leak-me"},
        headers=alice,
    )
    out = client.get("/api/admin/settings", headers=alice).json()
    assert out["feishu_app_id"] == "cli_x" and out["feishu_app_secret_set"] is True
    assert "leak-me" not in str(out)
    assert client.get("/api/admin/settings/features", headers=bob).json()["meeting_minutes"] is True
    out = client.put("/api/admin/settings", json={"image_api_key": ""}, headers=alice).json()
    assert out["image_api_key_set"] is False


def test_image_connection_test(client, alice, bob):
    url = "/api/admin/settings/image/test"
    assert client.post(url, json={}, headers=bob).status_code == 403
    assert client.post(url, json={}, headers=alice).json()["ok"] is False
    client.put(
        "/api/admin/settings",
        json={
            "image_api_base": "http://saved/v1",
            "image_api_key": "saved-key",
            "image_model": "m",
        },
        headers=alice,
    )
    calls = []

    async def fake_gen(base, key, model, prompt):
        calls.append((base, key, model))
        if key == "bad-key":
            raise RuntimeError("http://new/images/generations 返回 HTTP 401：bad key bad-key")
        return PNG

    client.app.state.image_generator = fake_gen
    ok = client.post(url, json={}, headers=alice).json()
    assert ok["ok"] and ok["format"] == "png" and ok["preview"].startswith("data:image/png;base64,")
    assert calls[-1] == ("http://saved/v1", "saved-key", "m")
    bad = client.post(
        url, json={"image_api_base": "http://new", "image_api_key": "bad-key"}, headers=alice
    ).json()
    assert calls[-1] == ("http://new", "bad-key", "m")
    assert bad["ok"] is False and "HTTP 401" in bad["error"] and "bad-key" not in bad["error"]
    assert "Key" in bad["hint"]


async def test_generate_image_reports_http_errors():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from team_bot.bots.avatar import generate_image

    class Deny(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b"invalid key")

        def log_message(self, *_args):
            """Keeps test output quiet."""

    httpd = HTTPServer(("127.0.0.1", 0), Deny)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with pytest.raises(RuntimeError, match="HTTP 401：invalid key"):
            await generate_image(f"http://127.0.0.1:{httpd.server_port}", "k", None, "p")
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_danger_rules_match(tmp_path):
    ctx = MatchContext(writable_roots=[str(tmp_path)])
    rules = effective_rules({})
    hit = lambda tool, inp: [r.id for r in match_rules(classify_tool(tool, inp), rules, ctx)]  # noqa: E731
    assert hit("Bash", {"command": "rm -rf build"}) == ["delete_files"]
    assert hit("Bash", {"command": "git push origin main"}) == ["git_push"]
    assert hit("Bash", {"command": "ls -la"}) == []
    assert hit("Write", {"file_path": str(tmp_path / "a.txt")}) == []
    assert hit("Write", {"file_path": "/etc/passwd"}) == ["write_outside_repo"]
    custom = effective_rules(
        {"disabled": ["git_push"], "extra": [{"label": "k", "kind": "shell", "pattern": "kubectl"}]}
    )
    assert [
        r.id for r in match_rules(classify_tool("Bash", {"command": "git push"}), custom, ctx)
    ] == []
    assert (
        len(match_rules(classify_tool("Bash", {"command": "kubectl delete pod"}), custom, ctx)) == 1
    )


def test_known_acp_agents_include_kimi_deepseek_zcode_codebuddy(monkeypatch, tmp_path):
    from team_bot.harness import acp
    from team_bot.harness.base import TurnRequest

    monkeypatch.setattr(acp.shutil, "which", lambda b: f"/bin/{b}")
    monkeypatch.delenv("ZCODE_BIN", raising=False)
    monkeypatch.setattr(acp, "ZCODE_BUNDLED", tmp_path / "missing.cjs")
    monkeypatch.setattr(acp.zcode_cli, "HOME", tmp_path / "none")
    drivers = {d.name: d for d in acp.known_acp_drivers()}
    agy = drivers["antigravity"]
    assert agy.argv == ["agy", "acp"]
    assert agy.version_argv == ["agy", "--version"]
    assert agy.session_catalog and agy.mode == "default"
    assert agy.command_for(TurnRequest("hi", str(tmp_path), writable_roots=["/r1", "/r2"])) == [
        "agy",
        "acp",
        "--add-dir",
        "/r1",
        "--add-dir",
        "/r2",
    ]
    assert drivers["kimi"].argv == ["kimi", "acp"]
    assert drivers["deepseek"].argv == ["dsh", "acp"]
    assert drivers["zcode"].argv == ["zcode-acp-server"]
    assert drivers["zcode"].version_argv == ["zcode", "--version"]
    assert drivers["zcode"].session_catalog and drivers["zcode"].env == {"ZCODE_ACP_MODE": "build"}
    cb = drivers["codebuddy"]
    assert cb.argv == ["codebuddy", "--acp"]
    req = TurnRequest("hi", str(tmp_path), model="glm-5.1", effort="high")
    assert cb.command_for(req) == ["codebuddy", "--acp", "--model", "glm-5.1", "--effort", "high"]
    assert cb.command_for(TurnRequest("hi", str(tmp_path), model="default")) == cb.argv
    assert drivers["kimi"].command_for(req) == ["kimi", "acp"]


def test_zcode_falls_back_to_the_desktop_app_cli(monkeypatch, tmp_path):
    from team_bot.harness import acp

    bundled = tmp_path / "zcode.cjs"
    bundled.write_text("")
    monkeypatch.delenv("ZCODE_BIN", raising=False)
    monkeypatch.setattr(acp, "ZCODE_BUNDLED", bundled)
    monkeypatch.setattr(acp.zcode_cli, "HOME", tmp_path / "none")
    monkeypatch.setattr(acp.shutil, "which", lambda b: None if b == "zcode" else f"/bin/{b}")
    zcode = next(d for d in acp.known_acp_drivers() if d.name == "zcode")
    assert zcode.version_argv == ["node", str(bundled), "--version"]
    assert "ZCODE_BIN" in zcode.env

    # No desktop app: the CLI team-bot unpacked on a Linux server.
    monkeypatch.setattr(acp, "ZCODE_BUNDLED", tmp_path / "missing.cjs")
    server = tmp_path / "share"
    (server / "glm").mkdir(parents=True)
    (server / "glm" / "zcode.cjs").write_text("")
    monkeypatch.setattr(acp.zcode_cli, "HOME", server)
    assert acp.zcode_driver().env["ZCODE_BIN"] == str(server / "glm" / "zcode.cjs")

    # A ``zcode`` launcher on PATH must not hide the unpacked CLI from the bridge.
    monkeypatch.setattr(acp.shutil, "which", lambda b: f"/bin/{b}")
    assert acp.zcode_driver().env["ZCODE_BIN"] == str(server / "glm" / "zcode.cjs")


def test_zcode_honors_zcode_bin(monkeypatch):
    from team_bot.harness import acp

    monkeypatch.setenv("ZCODE_BIN", "/opt/ZCode/resources/glm/zcode.cjs")
    zcode = next(d for d in acp.known_acp_drivers() if d.name == "zcode")
    assert zcode.version_argv == ["node", "/opt/ZCode/resources/glm/zcode.cjs", "--version"]
    monkeypatch.setenv("ZCODE_BIN", "/usr/local/bin/zcode")
    zcode = next(d for d in acp.known_acp_drivers() if d.name == "zcode")
    assert zcode.version_argv == ["/usr/local/bin/zcode", "--version"]


def test_parse_help_catalog():
    from team_bot.harness.acp import parse_help_catalog

    text = (
        "  --model <model>   Model for the current session. Please provide the model ID.\n"
        "      Currently supported: (auto, glm-5.1, kimi-k2.5)\n"
        "  --effort <level>  Reasoning effort level (low, medium, high)\n"
    )
    cat = parse_help_catalog(text)
    assert [m.id for m in cat.models] == ["auto", "glm-5.1", "kimi-k2.5"]
    assert cat.default_model == "auto" and cat.models[0].label == "自动"
    assert [e.id for e in cat.efforts] == ["low", "medium", "high"]
    assert parse_help_catalog("no lists").default_model == "default"


async def test_bridge_detect_requires_bridge_binary(monkeypatch):
    from team_bot.harness import acp

    monkeypatch.setattr(acp.shutil, "which", lambda b: None if b == "zcode-acp-server" else b)
    status = await acp.AcpDriver(
        "zcode", "ZCode", "zcode-acp-server", "zcode --version", install_hint=acp.ZCODE_HINT
    ).detect()
    assert status.available is False and "zcode-acp-server" in status.detail
    assert "npm i -g zcode-acp-server" in status.detail


def system_bot(client, headers, kind="bot_creator"):
    bots = client.get("/api/bots?scope=market", headers=headers).json()
    return next(b for b in bots if b["system_kind"] == kind)


def test_admin_edits_system_bot_and_resets(client, alice, bob):
    bot = system_bot(client, alice)
    assert bot["can_edit"] is True and system_bot(client, bob)["can_edit"] is False
    url = f"/api/bots/{bot['id']}"
    assert client.patch(url, json={"name": "x"}, headers=bob).status_code == 403
    out = client.patch(url, json={"name": "造物主", "description": "新人设"}, headers=alice)
    assert out.status_code == 200, out.text
    assert out.json()["name"] == "造物主"
    bad = client.patch(url, json={"visibility": "private"}, headers=alice)
    assert bad.status_code == 422
    private = paste_skill(client, alice)
    resp = client.patch(url, json={"extension_ids": [private["id"]]}, headers=alice)
    assert resp.status_code == 422
    assert client.delete(url, headers=alice).status_code == 403

    from team_bot.bots.presets import seed_system_bots

    with client.app.state.session_factory() as session:
        seed_system_bots(session)
    assert client.get(url, headers=bob).json()["name"] == "造物主"
    reset = client.post(f"{url}/reset", headers=alice).json()
    assert reset["name"] == bot["name"] and reset["description"] == bot["description"]


def test_others_edit_shared_fields_of_a_public_bot_that_allows_it(client, alice, bob):
    bot = make_bot(client, alice, api_key="sk-1", allow_edit=True)
    assert bot["allow_edit"] is False  # private bots cannot be opened for editing
    url = f"/api/bots/{bot['id']}"
    assert (
        client.patch(url, json={"visibility": "public"}, headers=alice).json()["can_edit"] is True
    )
    view = client.get(url, headers=bob).json()
    assert view["can_edit"] is False
    assert client.patch(url, json={"description": "x"}, headers=bob).status_code == 403

    resp = client.patch(url, json={"allow_edit": True}, headers=alice)
    assert resp.json()["allow_edit"] is True
    assert client.get(url, headers=bob).json()["can_edit"] is True
    resp = client.patch(url, json={"description": "改过的人设", "effort": "high"}, headers=bob)
    assert resp.status_code == 200, resp.text
    assert resp.json()["description"] == "改过的人设"
    assert resp.json()["has_api_key"] is None  # still masked for the editor

    for owner_only in ({"api_key": ""}, {"allow_edit": False}, {"danger_config": {}}):
        resp = client.patch(url, json=owner_only, headers=bob)
        assert resp.status_code == 422 and "owner_only_fields" in resp.text, owner_only
    private = paste_skill(client, bob)
    resp = client.patch(url, json={"extension_ids": [private["id"]]}, headers=bob)
    assert resp.status_code == 422 and "extension_not_public" in resp.text
    assert client.delete(url, headers=bob).status_code == 403

    # Making the bot private again closes it for others.
    client.patch(url, json={"visibility": "private"}, headers=alice)
    assert client.get(url, headers=alice).json()["allow_edit"] is False
