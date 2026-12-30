import json
import stat

from helpers import make_bot, open_dm

from team_bot.accounts import cli
from team_bot.accounts.service import account_env, codex_home
from team_bot.chats.context import build_context
from team_bot.models import Bot, Chat, ChatMember, HarnessAccount

TOKEN = "sk-ant-oat01-very-secret-token"


def _create(client, headers, **kw):
    body = {"harness": "claude", "name": "Alice 订阅", "kind": "subscription", "secret": TOKEN}
    resp = client.post("/api/accounts", json={**body, **kw}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_secret_is_write_only_and_encrypted(client, alice, bob):
    acc = _create(client, alice)
    assert TOKEN not in json.dumps(acc)
    assert acc["masked_secret"] == "••••••en" and acc["logged_in"] is True
    assert acc["created_by_name"] == "Alice"
    listed = client.get("/api/accounts", headers=bob).json()
    assert [a["id"] for a in listed] == [acc["id"]]
    assert listed[0]["can_delete"] is False
    with client.app.state.session_factory() as s:
        assert TOKEN.encode() not in s.get(HarnessAccount, acc["id"]).encrypted_secret


def test_validation(client, alice):
    missing = {"harness": "claude", "name": "x", "kind": "api_key"}
    assert client.post("/api/accounts", json=missing, headers=alice).status_code == 422
    bad_url = {**missing, "secret": "k", "base_url": "ftp://x"}
    assert client.post("/api/accounts", json=bad_url, headers=alice).status_code == 422
    sub_url = {**missing, "kind": "subscription", "secret": "k", "base_url": "https://r"}
    assert client.post("/api/accounts", json=sub_url, headers=alice).status_code == 422
    other = {**missing, "harness": "gemini", "secret": "k"}
    assert client.post("/api/accounts", json=other, headers=alice).status_code == 422
    # CodeBuddy subscriptions are tied to the server's home: API keys only.
    cb_sub = {**missing, "harness": "codebuddy", "kind": "subscription", "secret": "k"}
    assert client.post("/api/accounts", json=cb_sub, headers=alice).status_code == 422
    bad_region = {**missing, "harness": "zcode", "secret": "k", "region": "moon"}
    assert client.post("/api/accounts", json=bad_region, headers=alice).status_code == 422
    claude_region = {**missing, "secret": "k", "region": "zai"}
    assert client.post("/api/accounts", json=claude_region, headers=alice).status_code == 422
    zcode_url = {**missing, "harness": "zcode", "secret": "k", "base_url": "https://r"}
    assert client.post("/api/accounts", json=zcode_url, headers=alice).status_code == 422
    spaced = {**missing, "harness": "zcode", "secret": "has space"}
    assert client.post("/api/accounts", json=spaced, headers=alice).status_code == 422
    bad_auth = {"harness": "codex", "name": "c", "kind": "subscription", "secret": "nope"}
    assert client.post("/api/accounts", json=bad_auth, headers=alice).status_code == 422


def test_colleagues_edit_but_only_creator_or_admin_deletes(client, alice, bob):
    acc = _create(client, bob)
    resp = client.patch(
        f"/api/accounts/{acc['id']}", json={"name": "新名字", "secret": "sk-new-2"}, headers=bob
    )
    assert resp.json()["masked_secret"] == "••••••-2"
    carol_edit = client.patch(
        f"/api/accounts/{acc['id']}", json={"note": "额度满了"}, headers=alice
    )
    assert carol_edit.json()["updated_by_name"] == "Alice"
    mine = _create(client, alice)
    assert client.delete(f"/api/accounts/{mine['id']}", headers=bob).status_code == 403
    # Alice registered first, so she is the admin.
    assert client.delete(f"/api/accounts/{acc['id']}", headers=alice).status_code == 204
    assert client.delete(f"/api/accounts/{mine['id']}", headers=alice).status_code == 204
    assert client.get("/api/accounts", headers=alice).json() == []


def test_one_default_per_harness(client, alice):
    a = _create(client, alice, is_default=True)
    b = _create(client, alice, name="B")
    c = _create(client, alice, harness="codex", kind="subscription", secret=None, is_default=True)
    client.post(f"/api/accounts/{b['id']}/default", json={"on": True}, headers=alice)
    rows = {r["id"]: r["is_default"] for r in client.get("/api/accounts", headers=alice).json()}
    assert rows == {a["id"]: False, b["id"]: True, c["id"]: True}
    client.post(f"/api/accounts/{b['id']}/default", json={"on": False}, headers=alice)
    rows = {r["id"]: r["is_default"] for r in client.get("/api/accounts", headers=alice).json()}
    assert rows[b["id"]] is False


def test_claude_env_mapping(client, tmp_path):
    cipher = client.app.state.cipher
    acc = HarnessAccount(id=1, harness="claude", kind="subscription")
    from team_bot.accounts.service import set_secret

    set_secret(cipher, acc, "tok")
    env = account_env(cipher, tmp_path, acc)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok"
    # Inherited relay settings are blanked so they cannot win.
    assert env["ANTHROPIC_BASE_URL"] == env["ANTHROPIC_AUTH_TOKEN"] == ""
    assert env["ANTHROPIC_API_KEY"] == env["ANTHROPIC_MODEL"] == ""

    acc.kind, acc.base_url, acc.model = "api_key", "https://relay.test", "claude-x"
    env = account_env(cipher, tmp_path, acc)
    assert env["ANTHROPIC_BASE_URL"] == "https://relay.test"
    assert env["ANTHROPIC_AUTH_TOKEN"] == "tok" and env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_MODEL"] == "claude-x" and env["CLAUDE_CODE_OAUTH_TOKEN"] == ""

    acc.base_url = None
    assert account_env(cipher, tmp_path, acc)["ANTHROPIC_API_KEY"] == "tok"


def test_codex_home_is_private_and_shares_config(tmp_path):
    server = tmp_path / "server"
    server.mkdir()
    (server / "config.toml").write_text('model = "gpt"\n')
    path = codex_home(tmp_path / "home", 7, server_home=server)
    assert path == tmp_path / "home" / "accounts" / "7" / "codex"
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert (path / "config.toml").read_text() == 'model = "gpt"\n'


def _context(client, alice, fake, harness, **bot_fields):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    session = client.app.state.session_factory()
    row = session.get(Bot, bot["id"])
    row.harness = harness
    for k, v in bot_fields.items():
        setattr(row, k, v)
    session.commit()
    member = session.query(ChatMember).filter_by(chat_id=chat["id"], bot_id=bot["id"]).one()
    state = client.app.state
    ctx = build_context(
        session, state.cipher, state.settings.home, session.get(Chat, chat["id"]), member
    )
    session.close()
    return ctx


def test_bot_follows_default_or_its_own_account(client, alice, fake):
    default = _create(client, alice, secret="default-token", is_default=True)
    own = _create(client, alice, secret="own-token")
    ctx = _context(client, alice, fake, "claude")
    assert ctx.env["CLAUDE_CODE_OAUTH_TOKEN"] == "default-token"
    ctx = _context(client, alice, fake, "claude", account_id=own["id"])
    assert ctx.env["CLAUDE_CODE_OAUTH_TOKEN"] == "own-token"
    # An account for another harness is ignored.
    codex = _create(client, alice, harness="codex", kind="subscription", secret=None)
    ctx = _context(client, alice, fake, "claude", account_id=codex["id"])
    assert ctx.env["CLAUDE_CODE_OAUTH_TOKEN"] == "default-token"
    assert default["id"]


def test_bot_api_key_beats_accounts(client, alice, fake):
    _create(client, alice, is_default=True)
    from team_bot.bots.service import set_api_key

    bot = make_bot(client, alice)
    with client.app.state.session_factory() as s:
        set_api_key(client.app.state.cipher, s.get(Bot, bot["id"]), "bot-key")
        s.commit()
    chat = open_dm(client, alice, bot["id"])
    session = client.app.state.session_factory()
    row = session.get(Bot, bot["id"])
    row.harness = "claude"
    session.commit()
    member = session.query(ChatMember).filter_by(chat_id=chat["id"], bot_id=bot["id"]).one()
    state = client.app.state
    ctx = build_context(
        session, state.cipher, state.settings.home, session.get(Chat, chat["id"]), member
    )
    session.close()
    assert ctx.env["ANTHROPIC_API_KEY"] == "bot-key"
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in ctx.env


def test_codex_account_gets_its_own_home_and_session(client, alice, fake):
    acc = _create(client, alice, harness="codex", kind="subscription", secret=None)
    ctx = _context(client, alice, fake, "codex", account_id=acc["id"])
    assert ctx.env["CODEX_HOME"].endswith(f"accounts/{acc['id']}/codex")
    assert ctx.driver_key.endswith(f"#account-{acc['id']}")


def test_pasted_codex_auth_counts_as_login(client, alice):
    auth = json.dumps({"tokens": {"refresh_token": "r"}})
    acc = _create(client, alice, harness="codex", kind="subscription", secret=auth)
    assert acc["logged_in"] is True and acc["masked_secret"] is None
    path = codex_home(client.app.state.settings.home, acc["id"]) / "auth.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    client.delete(f"/api/accounts/{acc['id']}", headers=alice)
    assert not path.exists()


def test_bot_account_validation_and_harness_switch(client, alice, fake):
    acc = _create(client, alice)
    bad = client.post(
        "/api/bots", json={"name": "B", "harness": "fake", "account_id": acc["id"]}, headers=alice
    )
    assert bad.status_code == 422
    bot = make_bot(client, alice)
    with client.app.state.session_factory() as s:
        s.get(Bot, bot["id"]).harness = "claude"
        s.commit()
    resp = client.patch(f"/api/bots/{bot['id']}", json={"account_id": acc["id"]}, headers=alice)
    assert resp.json()["account_id"] == acc["id"]
    listed = client.get("/api/accounts", headers=alice).json()
    assert listed[0]["bot_count"] == 1
    resp = client.patch(f"/api/bots/{bot['id']}", json={"harness": "fake"}, headers=alice)
    assert resp.json()["account_id"] is None


def _script(tmp_path, body: str) -> str:
    path = tmp_path / "fakecli"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


def test_check_reports_cli_output_without_secrets(client, alice, tmp_path, monkeypatch):
    exe = _script(tmp_path, 'echo "token is $CLAUDE_CODE_OAUTH_TOKEN"\n')
    monkeypatch.setattr(cli, "binary", lambda name: exe)
    acc = _create(client, alice)
    out = client.post(f"/api/accounts/{acc['id']}/test", headers=alice).json()
    assert out["status"] == "ok"
    assert out["status_detail"] == "token is ***"

    monkeypatch.setattr(cli, "binary", lambda name: _script(tmp_path, "echo quota; exit 3\n"))
    out = client.post(f"/api/accounts/{acc['id']}/test", headers=alice).json()
    assert out["status"] == "error" and out["status_detail"] == "quota"


def test_codex_device_login(client, alice, tmp_path, monkeypatch):
    exe = _script(
        tmp_path,
        'printf "\\033[1mhttps://auth.openai.com/codex/device\\033[0m\\n"\n'
        'echo "  ABCD-12345"\n'
        "sleep 0.3\n"
        'echo "{}" > "$CODEX_HOME/auth.json"\n',
    )
    monkeypatch.setattr(cli, "binary", lambda name: exe)
    acc = _create(client, alice, harness="codex", kind="subscription", secret=None)
    assert acc["logged_in"] is False
    resp = client.post(f"/api/accounts/{acc['id']}/login", headers=alice)
    assert resp.status_code == 200, resp.text
    job = resp.json()
    assert job["url"] == "https://auth.openai.com/codex/device"
    assert job["code"] == "ABCD-12345" and job["status"] == "running"

    from helpers import wait_for

    done = wait_for(
        lambda: (
            j
            if (j := client.get(f"/api/accounts/{acc['id']}/login", headers=alice).json())["status"]
            != "running"
            else None
        )
    )
    assert done["status"] == "done"
    listed = client.get("/api/accounts", headers=alice).json()
    assert listed[0]["logged_in"] is True


def test_device_login_only_for_codex_subscriptions(client, alice):
    acc = _create(client, alice)
    assert client.post(f"/api/accounts/{acc['id']}/login", headers=alice).status_code == 422


def test_codebuddy_api_key_env(client, alice):
    acc = _create(
        client,
        alice,
        harness="codebuddy",
        kind="api_key",
        secret="cb-key",
        region="internal",
        model="glm-5",
    )
    assert acc["region"] == "internal" and acc["logged_in"] is True
    state = client.app.state
    with state.session_factory() as s:
        env = account_env(state.cipher, state.settings.home, s.get(HarnessAccount, acc["id"]))
    assert env == {
        "CODEBUDDY_API_KEY": "cb-key",
        "CODEBUDDY_AUTH_TOKEN": "",
        "CODEBUDDY_INTERNET_ENVIRONMENT": "internal",
        "CODEBUDDY_BASE_URL": "",
        "CODEBUDDY_MODEL": "glm-5",
    }
    # Overseas edition is the default; a custom endpoint is allowed.
    acc = _create(
        client, alice, harness="codebuddy", kind="api_key", secret="k", base_url="https://g/"
    )
    assert acc["region"] == "" and acc["base_url"] == "https://g"


def test_zcode_api_key_writes_owner_only_bridge_file(client, alice, fake):
    acc = _create(client, alice, harness="zcode", kind="api_key", secret="zk-1", region="bigmodel")
    assert acc["logged_in"] is True and acc["masked_secret"]
    home = client.app.state.settings.home
    zhome = home / "accounts" / str(acc["id"]) / "zcode" / ".zcode"
    path = zhome / "v2" / "acp-accounts.json"
    assert json.loads(path.read_text()) == {
        "version": 1,
        "accounts": {"bigmodel": {"apiKey": "zk-1"}},
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(zhome.stat().st_mode) == 0o700

    # Switching platform rewrites the file for the new family.
    resp = client.patch(f"/api/accounts/{acc['id']}", json={"region": "zai"}, headers=alice)
    assert resp.status_code == 200 and resp.json()["region"] == "zai"
    assert json.loads(path.read_text())["accounts"] == {"zai": {"apiKey": "zk-1"}}

    ctx = _context(client, alice, fake, "zcode", account_id=acc["id"])
    assert ctx.env["ZCODE_HOME"] == str(zhome)
    assert ctx.env["ZCODE_DATA_BASE_DIR"] == str(zhome.parent)
    assert ctx.env["ZCODE_PROVIDER"] == "builtin:zai-coding-plan"
    assert ctx.driver_key.endswith(f"#account-{acc['id']}")


def test_zcode_subscription_login(client, alice, tmp_path, monkeypatch):
    exe = _script(
        tmp_path,
        'echo "Open this URL to sign in:"\n'
        'echo "  https://zcode.z.ai/oauth?args=$1-$2-$3"\n'
        "sleep 0.3\n"
        'echo "{}" > "$ZCODE_DATA_BASE_DIR/.zcode/v2/credentials.json"\n',
    )
    from team_bot.accounts import routes

    monkeypatch.setattr(routes, "find_zcode_cli", lambda: exe)
    acc = _create(client, alice, harness="zcode", kind="subscription", secret=None)
    assert acc["region"] == "zai" and acc["logged_in"] is False
    # A subscription is a login, not a pasted secret.
    resp = client.patch(f"/api/accounts/{acc['id']}", json={"secret": "x"}, headers=alice)
    assert resp.status_code == 422
    out = client.post(f"/api/accounts/{acc['id']}/test", headers=alice).json()
    assert out["status"] == "error" and out["status_detail"] == "还没有登录"

    job = client.post(f"/api/accounts/{acc['id']}/login", headers=alice).json()
    assert job["url"] == "https://zcode.z.ai/oauth?args=login-zai---no-browser"
    assert job["code"] is None and job["status"] == "running"

    from helpers import wait_for

    done = wait_for(
        lambda: (
            j
            if (j := client.get(f"/api/accounts/{acc['id']}/login", headers=alice).json())["status"]
            != "running"
            else None
        )
    )
    assert done["status"] == "done"
    assert client.get("/api/accounts", headers=alice).json()[0]["logged_in"] is True


def test_acp_check_refuses_tools_and_flags_missing_login(monkeypatch):
    import asyncio

    from team_bot.harness.base import TurnDone, TurnError

    seen = {}

    class Driver:
        def __init__(self, events):
            self.events = events

        async def run(self, req, approver, control):
            seen["env"] = req.env
            seen["approved"] = await approver(None)
            for e in self.events:
                yield e

    ok = asyncio.run(cli.check("zcode", {"ZCODE_HOME": "/h"}, [], Driver([TurnDone("OK")])))
    assert ok == (True, "OK")
    assert seen == {"env": {"ZCODE_HOME": "/h"}, "approved": False}
    login = Driver([TurnDone("Authentication required. Please use /login command")])
    assert asyncio.run(cli.check("codebuddy", {}, [], login))[0] is False
    missing_host = Driver([TurnDone("codex-code-mode-host: host executable was not found\nOK")])
    assert asyncio.run(cli.check("codebuddy", {}, [], missing_host))[0] is False
    err = Driver([TurnError("codebuddy: bad key sk-1")])
    assert asyncio.run(cli.check("codebuddy", {}, ["sk-1"], err)) == (
        False,
        "codebuddy: bad key ***",
    )
    assert asyncio.run(cli.check("zcode", {}, [], None))[0] is False


def test_claude_runs_skip_user_settings(tmp_path):
    """settings.json env would otherwise override the chosen account."""
    from team_bot.harness.base import TurnRequest
    from team_bot.harness.claude import ClaudeDriver

    async def approve(_req):
        return True

    driver = ClaudeDriver.__new__(ClaudeDriver)
    opts = driver._options(TurnRequest("hi", str(tmp_path), env={"X": "1"}), approve)
    assert opts.setting_sources == [] and opts.env == {"X": "1"}


def test_server_login_check_masks_server_credentials(client, bob, tmp_path, monkeypatch):
    """Anyone can check the server's own CLI login; its env secrets stay hidden."""
    statuses = client.get("/api/accounts/server", headers=bob).json()
    assert {s["status"] for s in statuses} == {"unknown"}
    assert "claude" in [s["harness"] for s in statuses]

    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "relay-very-secret")
    exe = _script(tmp_path, 'echo "via $ANTHROPIC_AUTH_TOKEN"\n')
    monkeypatch.setattr(cli, "binary", lambda name: exe)
    out = client.post("/api/accounts/server/claude/test", headers=bob).json()
    assert out["status"] == "ok" and "relay-very-secret" not in out["detail"]

    monkeypatch.setattr(cli, "binary", lambda name: _script(tmp_path, "echo 未登录; exit 1\n"))
    out = client.post("/api/accounts/server/claude/test", headers=bob).json()
    assert (out["status"], out["detail"]) == ("failed", "未登录")
    listed = {s["harness"]: s for s in client.get("/api/accounts/server", headers=bob).json()}
    assert listed["claude"]["status"] == "failed" and listed["codex"]["status"] == "unknown"
    assert client.post("/api/accounts/server/nope/test", headers=bob).status_code == 422


def test_antigravity_subscription_login_and_isolation(client, alice, fake, tmp_path, monkeypatch):
    """Two Antigravity accounts get isolated --gemini-dir homes and paste-code OAuth login."""
    from team_bot.accounts.service import ANTIGRAVITY_DIR_ENV, antigravity_token_path
    from team_bot.harness.acp import known_acp_drivers

    # Only subscription is supported for Antigravity, and secrets cannot be pasted.
    bad_kind = {"harness": "antigravity", "name": "AG Key", "kind": "api_key", "secret": "k"}
    assert client.post("/api/accounts", json=bad_kind, headers=alice).status_code == 422

    acc1 = _create(
        client, alice, harness="antigravity", name="Alice AG", kind="subscription", secret=None
    )
    acc2 = _create(
        client, alice, harness="antigravity", name="Bob AG", kind="subscription", secret=None
    )
    assert acc1["logged_in"] is False and acc2["logged_in"] is False
    assert (
        client.patch(
            f"/api/accounts/{acc1['id']}", json={"secret": "nope"}, headers=alice
        ).status_code
        == 422
    )

    # Fake agy 1.6.4+ CLI: prints Google OAuth URL, reads pasted code from stdin,
    # writes unified token under isolated HOME.
    exe = _script(
        tmp_path,
        'echo "Open this URL in a browser to sign in with Google:"\n'
        'echo "  https://accounts.google.com/o/oauth2/auth?state=s1"\n'
        'printf "Paste the authorization code and press Enter: "\n'
        "read -r code\n"
        'if [ "$code" = "bad-secret-code" ]; then\n'
        '  echo "invalid code: $code"\n'
        "  exit 1\n"
        "fi\n"
        'mkdir -p "$HOME/.gemini/antigravity-cli"\n'
        'touch "$HOME/.gemini/antigravity-unified-session"\n'
        'echo "{\\"code\\":\\"$code\\"}" > "$HOME/.gemini/antigravity-cli/antigravity-oauth-token-unified"\n'
        'echo "Signed in successfully"\n',
    )
    monkeypatch.setattr(cli, "binary", lambda name: exe if name == "agy" else None)

    # Account 1 succeeds with pasted code (unified token file).
    job = client.post(f"/api/accounts/{acc1['id']}/login", headers=alice).json()
    assert job["status"] == "running" and job["needs_input"] is True
    assert job["url"] == "https://accounts.google.com/o/oauth2/auth?state=s1"
    done = client.post(
        f"/api/accounts/{acc1['id']}/login/code",
        json={"code": "good-oauth-code"},
        headers=alice,
    ).json()
    assert done["status"] == "done"
    tok1 = antigravity_token_path(client.app.state.settings.home, acc1["id"])
    assert tok1.name == "antigravity-oauth-token-unified"
    assert tok1.is_file() and "good-oauth-code" in tok1.read_text()

    # Legacy token filename (agy <= 1.6.1 / SSH mode) is also accepted.
    acc3 = _create(
        client, alice, harness="antigravity", name="Carol AG", kind="subscription", secret=None
    )
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    legacy_exe = _script(
        legacy_dir,
        'echo "https://accounts.google.com/o/oauth2/auth?state=s3"\n'
        "read -r code\n"
        'mkdir -p "$HOME/.gemini/antigravity-cli"\n'
        'echo "{\\"legacy\\":\\"$code\\"}" > "$HOME/.gemini/antigravity-cli/antigravity-oauth-token"\n',
    )
    monkeypatch.setattr(cli, "binary", lambda name: legacy_exe if name == "agy" else None)
    client.post(f"/api/accounts/{acc3['id']}/login", headers=alice)
    done3 = client.post(
        f"/api/accounts/{acc3['id']}/login/code",
        json={"code": "legacy-code"},
        headers=alice,
    ).json()
    assert done3["status"] == "done"
    monkeypatch.setattr(cli, "binary", lambda name: exe if name == "agy" else None)

    # Account 2 failure scrubs the pasted code from the error message.
    client.post(f"/api/accounts/{acc2['id']}/login", headers=alice)
    failed = client.post(
        f"/api/accounts/{acc2['id']}/login/code",
        json={"code": "bad-secret-code"},
        headers=alice,
    ).json()
    assert failed["status"] == "failed"
    assert "bad-secret-code" not in failed["message"] and "***" in failed["message"]

    # All accounts stay isolated in DB, context driver_key, HOME, and --gemini-dir args.
    by_id = {a["id"]: a for a in client.get("/api/accounts", headers=alice).json()}
    assert by_id[acc1["id"]]["logged_in"] is True
    assert by_id[acc2["id"]]["logged_in"] is False
    assert by_id[acc3["id"]]["logged_in"] is True

    ctx1 = _context(client, alice, fake, "antigravity", account_id=acc1["id"])
    ctx2 = _context(client, alice, fake, "antigravity", account_id=acc2["id"])
    assert ctx1.env[ANTIGRAVITY_DIR_ENV].endswith(f"accounts/{acc1['id']}/antigravity/.gemini")
    assert ctx2.env[ANTIGRAVITY_DIR_ENV].endswith(f"accounts/{acc2['id']}/antigravity/.gemini")
    assert ctx1.env["HOME"].endswith(f"accounts/{acc1['id']}/antigravity")
    assert ctx2.env["HOME"].endswith(f"accounts/{acc2['id']}/antigravity")
    assert ctx1.env["DBUS_SESSION_BUS_ADDRESS"] == "disabled:"
    assert ctx1.env["SSH_CONNECTION"] == ""
    assert ctx1.driver_key.endswith(f"#account-{acc1['id']}")
    assert ctx2.driver_key.endswith(f"#account-{acc2['id']}")
    assert ctx1.driver_key != ctx2.driver_key

    ag_drv = next(d for d in known_acp_drivers() if d.name == "antigravity")
    argv, proc_env = ag_drv._process_spec(ag_drv.argv, ctx1.env)
    assert "--gemini-dir" in argv
    assert argv[argv.index("--gemini-dir") + 1] == ctx1.env[ANTIGRAVITY_DIR_ENV]
    assert ANTIGRAVITY_DIR_ENV not in proc_env

    # Deleting account cleans up its token directory.
    assert client.delete(f"/api/accounts/{acc1['id']}", headers=alice).status_code == 204
    assert not tok1.exists()


def test_antigravity_home_links_server_ssh_safely(tmp_path):
    """Isolated Antigravity HOME links ~/.ssh & ~/.gitconfig without deleting targets on cleanup."""
    from team_bot.accounts.service import antigravity_home, remove_files

    server_home = tmp_path / "server"
    (server_home / ".ssh").mkdir(parents=True)
    key = server_home / ".ssh" / "id_ed25519.pub"
    key.write_text("ssh-ed25519 AAAA test\n")
    gitconfig = server_home / ".gitconfig"
    gitconfig.write_text("[user]\n\tname = Bot\n")

    bot_home = tmp_path / "team-bot"
    ag = antigravity_home(bot_home, 42, server_home=server_home)
    assert (ag / ".ssh").is_symlink() and (
        ag / ".ssh" / "id_ed25519.pub"
    ).read_text() == key.read_text()
    assert (ag / ".gitconfig").is_symlink()

    remove_files(bot_home, 42)
    assert not ag.exists()
    assert key.is_file() and gitconfig.is_file()
