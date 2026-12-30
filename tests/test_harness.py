import sys
from pathlib import Path

from team_bot.harness.acp import AcpDriver
from team_bot.harness.base import (
    SessionId,
    TextDelta,
    Thinking,
    ToolFinished,
    ToolStarted,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
    Usage,
    classify_tool,
)
from team_bot.harness.codex import CodexDriver
from team_bot.harness.fake import FakeDriver
from team_bot.harness.registry import HarnessRegistry
from team_bot.harness.runlog import RunLog

FAKES = Path(__file__).parent / "fakes"


async def collect(gen):
    return [e async for e in gen]


def allow(seen=None):
    async def approver(req):
        if seen is not None:
            seen.append(req)
        return True

    return approver


async def deny(req):
    return False


def test_classify_tool():
    assert classify_tool("Bash", {"command": "ls"}).kind == "shell"
    w = classify_tool("Write", {"file_path": "/a/b"})
    assert w.kind == "write" and w.paths == ["/a/b"]
    assert classify_tool("mcp__x__y", {}).kind == "mcp"
    assert classify_tool("Glob", {}).kind == "read"


async def test_fake_driver_flow(tmp_path):
    seen = []
    events = await collect(
        FakeDriver().run(TurnRequest("hi\n!sh ls", str(tmp_path)), allow(seen), TurnControl())
    )
    assert isinstance(events[0], SessionId)
    assert TextDelta("echo: hi\n") in events
    assert any(isinstance(e, ToolFinished) and e.ok for e in events)
    assert seen[0].command == "ls"
    assert isinstance(events[-1], TurnDone)


async def test_fake_driver_interrupt(tmp_path):
    control = TurnControl()
    control.interrupt()
    events = await collect(
        FakeDriver().run(TurnRequest("!sleep 5", str(tmp_path)), allow(), control)
    )
    assert events[-1] == TurnError("interrupted", interrupted=True)


class FakeCodex(CodexDriver):
    async def _connect(self, cwd=None, env=None):
        self.binary = sys.executable
        from team_bot.harness.jsonrpc import JsonRpcProcess

        rpc = JsonRpcProcess([sys.executable, str(FAKES / "fake_codex.py")], cwd=cwd, version=None)
        await rpc.start()
        await rpc.request("initialize", {})
        await rpc.notify("initialized")
        return rpc


async def test_codex_driver_approves_and_streams(tmp_path):
    seen = []
    events = await collect(
        FakeCodex().run(TurnRequest("echo hi", str(tmp_path)), allow(seen), TurnControl())
    )
    assert events[0] == SessionId("thr-1")
    assert any(isinstance(e, ToolStarted) and e.name == "shell" for e in events)
    assert seen[0].kind == "shell" and seen[0].command == "echo hi"
    assert TextDelta("decision=accept") in events
    assert events[-1] == TurnDone("decision=accept")


async def test_codex_driver_decline(tmp_path):
    events = await collect(FakeCodex().run(TurnRequest("rm x", str(tmp_path)), deny, TurnControl()))
    assert any(isinstance(e, ToolFinished) and not e.ok for e in events)
    assert events[-1] == TurnDone("decision=decline")


async def test_codex_driver_ignores_subagent_turn_completion_but_approves_tools(tmp_path):
    """Codex 0.180 broadcasts subagent thread notifications on the same RPC stream.

    Subagent messages and turn/completed must not leak into or prematurely end the
    main turn, while subagent approval requests still pass through danger rules.
    """
    seen = []
    events = await collect(
        FakeCodex().run(TurnRequest("with-subagent", str(tmp_path)), allow(seen), TurnControl())
    )
    assert seen[0].kind == "write" and seen[0].paths == ["/etc/hosts"]
    assert not any(isinstance(e, ToolStarted) and e.id == "sub-edit-1" for e in events)
    assert not any(isinstance(e, TextDelta) and "subagent" in e.text for e in events)
    assert events[-1] == TurnDone("main-ok:accept")


async def test_codex_catalog():
    cat = await FakeCodex().catalog()
    assert cat.default_model == "gpt-x"
    assert [e.id for e in cat.efforts] == ["low", "medium"]
    assert [e.id for e in cat.model_efforts["gpt-x"]] == ["low", "medium"]


async def test_acp_driver(tmp_path):
    drv = AcpDriver("t", "T", f"{sys.executable} {FAKES / 'fake_acp.py'}")
    seen = []
    req = TurnRequest("do it", str(tmp_path), system_prompt="be nice")
    events = await collect(drv.run(req, allow(seen), TurnControl()))
    assert events[0] == SessionId("s-1")
    assert seen[0].kind == "shell" and seen[0].command == "rm -rf build"
    assert events[-1] == TurnDone("chose=yes;has_instr=True;cfg=m-a/low;mode=-")
    events = await collect(drv.run(req, deny, TurnControl()))
    assert events[-1] == TurnDone("chose=no;has_instr=True;cfg=m-a/low;mode=-")


async def test_acp_end_of_turn_replay_is_deduped(tmp_path):
    """ZCode re-sends each finished message as one full chunk after streaming it.

    The streamed text and the finished reply must each contain it once.
    """
    drv = AcpDriver("t", "T", f"{sys.executable} {FAKES / 'fake_acp.py'}")
    events = await collect(drv.run(TurnRequest("do it", str(tmp_path)), allow(), TurnControl()))
    streamed = "".join(e.text for e in events if isinstance(e, TextDelta))
    done = next(e for e in events if isinstance(e, TurnDone))
    assert streamed.count("chose=yes") == 1
    assert done.text.count("chose=yes") == 1


async def test_acp_session_catalog_and_selection(tmp_path):
    """Models come from the session's config options and are set per turn.

    The driver's own env (ZCode's safe mode) wins over the bot's.
    """
    drv = AcpDriver(
        "t",
        "T",
        f"{sys.executable} {FAKES / 'fake_acp.py'}",
        session_catalog=True,
        env={"FAKE_MODE": "build"},
    )
    cat = await drv.catalog()
    assert [(o.id, o.label) for o in cat.models] == [("m-a", "Model A"), ("m-b", "Model B")]
    assert [o.id for o in cat.efforts] == ["low", "max"]
    assert (cat.default_model, cat.default_effort) == ("m-a", "low")
    req = TurnRequest("hi", str(tmp_path), model="m-b", effort="max", env={"FAKE_MODE": "yolo"})
    seen = []
    events = await collect(drv.run(req, allow(seen), TurnControl()))
    # The bare permission request still reaches the danger rules as a shell call.
    assert seen[0].kind == "shell" and seen[0].command == "rm -rf build"
    assert sum(isinstance(e, ToolStarted) for e in events) == 1
    assert events[-1] == TurnDone("chose=yes;has_instr=False;cfg=m-b/max;mode=build")
    req = TurnRequest("hi", str(tmp_path), model="not-offered")
    events = await collect(drv.run(req, allow([]), TurnControl()))
    assert events[-1].text.endswith("cfg=m-a/low;mode=build")
    # An agent without a current model gets the first offered one, since
    # ZCode refuses to run otherwise ("Select a model before continuing").
    for model in (None, "not-offered"):
        req = TurnRequest("hi", str(tmp_path), model=model, env={"FAKE_NO_MODEL": "1"})
        events = await collect(drv.run(req, allow([]), TurnControl()))
        assert events[-1].text.endswith("cfg=m-a/low;mode=build"), events[-1]


async def test_acp_stale_resumed_session_falls_back_to_a_new_one(tmp_path):
    """A resumed session that cannot start its model is replaced, not reported."""
    drv = AcpDriver("t", "T", f"{sys.executable} {FAKES / 'fake_acp.py'}", session_catalog=True)
    req = TurnRequest(
        "hi", str(tmp_path), resume="old", system_prompt="p", env={"FAKE_STALE_LOAD": "1"}
    )
    events = await collect(drv.run(req, allow([]), TurnControl()))
    assert [e for e in events if isinstance(e, SessionId)] == [SessionId("old"), SessionId("s-1")]
    assert events[-1] == TurnDone("chose=yes;has_instr=True;cfg=m-a/low;mode=-")


async def test_acp_dynamic_config_mode_and_raw_output(tmp_path):
    """Antigravity narrows effort options per model, enforces mode, and sends rawOutput."""
    drv = AcpDriver(
        "antigravity",
        "Antigravity",
        f"{sys.executable} {FAKES / 'fake_acp.py'}",
        session_catalog=True,
        mode="default",
    )
    req = TurnRequest(
        "hi",
        str(tmp_path),
        model="m-b",
        effort="max",
        env={"FAKE_DYNAMIC_EFFORT": "1", "FAKE_INITIAL_MODE": "auto", "FAKE_RAW_OUTPUT": "1"},
    )
    events = await collect(drv.run(req, allow([]), TurnControl()))
    finished = next(e for e in events if isinstance(e, ToolFinished))
    assert finished.ok and finished.output == "raw-ok"
    # Model switched to m-b, unsupported effort "max" was skipped, and mode reset to default.
    assert events[-1] == TurnDone("chose=yes;has_instr=False;cfg=m-b/low;mode=default")

    # Catalog also captures per-model efforts so the UI can filter them dynamically.
    cat = await drv.catalog(env={"FAKE_DYNAMIC_EFFORT": "1"})
    assert [e.id for e in cat.model_efforts["m-a"]] == ["low", "max"]
    assert [e.id for e in cat.model_efforts["m-b"]] == ["low"]


def test_acp_tool_request_normalizes_antigravity_tools():
    from team_bot.danger.rules import BUILTIN_RULES, MatchContext, match_rules
    from team_bot.harness.acp import _tool_request

    shell = _tool_request(
        {
            "name": "run_command",
            "kind": "execute",
            "title": "Run shell",
            "rawInput": {"CommandLine": "rm -rf /tmp/x"},
        }
    )
    assert shell.kind == "shell" and shell.command == "rm -rf /tmp/x"
    assert [r.id for r in match_rules(shell, BUILTIN_RULES, MatchContext())] == ["delete_files"]

    edit = _tool_request(
        {
            "name": "write_file",
            "kind": "edit",
            "title": "File out.txt",
            "rawInput": {"Path": "/etc/hosts"},
        }
    )
    assert edit.kind == "write" and edit.paths == ["/etc/hosts"]
    assert [r.id for r in match_rules(edit, BUILTIN_RULES, MatchContext(("/repo",)))] == [
        "write_outside_repo"
    ]

    secret = _tool_request(
        {
            "name": "mcp_team-bot_get_secret",
            "kind": "other",
            "title": "Run mcp_team-bot_get_secret",
            "rawInput": {"name": "TOKEN"},
        }
    )
    assert secret.kind == "mcp" and secret.tool == "mcp__team-bot__get_secret"
    assert [r.id for r in match_rules(secret, BUILTIN_RULES, MatchContext())] == ["read_secret"]

    mail = _tool_request(
        {
            "name": "mcp_team-bot_send_email",
            "kind": "other",
            "title": "Run mcp_team-bot_send_email",
            "rawInput": {"to": "a@b.c"},
        }
    )
    assert mail.kind == "mcp" and mail.tool == "mcp__team-bot__send_email"
    assert [r.id for r in match_rules(mail, BUILTIN_RULES, MatchContext())] == ["send_email"]


def test_parse_session_catalog_legacy_models():
    from team_bot.harness.acp import parse_session_catalog

    cat = parse_session_catalog(
        {"models": {"currentModelId": "x", "availableModels": [{"modelId": "x", "name": "X"}]}}
    )
    assert [o.id for o in cat.models] == ["x"] and cat.default_model == "x" and cat.efforts == []
    assert parse_session_catalog({}).default_model == "default"


def test_parse_session_catalog_grouped_options():
    """DeepSeek Harness nests its models in ACP option groups."""
    from team_bot.harness.acp import parse_session_catalog

    flash, pro = '["ds","v4-flash"]', '["ds","v4-pro"]'
    cat = parse_session_catalog(
        {
            "configOptions": [
                {
                    "id": "model",
                    "category": "model",
                    "type": "select",
                    "currentValue": flash,
                    "options": [
                        {
                            "group": "ds",
                            "name": "DeepSeek",
                            "options": [
                                {"value": flash, "name": "V4 Flash"},
                                {"value": pro, "name": "V4 Pro"},
                            ],
                        }
                    ],
                },
                {
                    "id": "reasoning_effort",
                    "category": "thought_level",
                    "type": "select",
                    "currentValue": "high",
                    "options": [{"value": "off", "name": "Off"}, {"value": "high", "name": "High"}],
                },
            ]
        }
    )
    assert [(o.id, o.label) for o in cat.models] == [(flash, "V4 Flash"), (pro, "V4 Pro")]
    assert cat.default_model == flash
    assert [o.id for o in cat.efforts] == ["off", "high"] and cat.default_effort == "high"


async def test_registry_describe():
    reg = HarnessRegistry([FakeDriver()])
    [info] = await reg.describe()
    assert info["name"] == "fake" and info["available"]
    assert info["default_model"] == "fake-small"


def test_runlog(tmp_path):
    log = RunLog(tmp_path, "r1")
    log.event(TextDelta("x"))
    assert '"TextDelta"' in log.path.read_text()


def test_harness_api(client, alice):
    client.app.state.harnesses = HarnessRegistry([FakeDriver()])
    resp = client.get("/api/harnesses", headers=alice)
    assert resp.status_code == 200
    assert resp.json()[0]["models"][0]["id"] == "fake-small"
    assert client.get("/api/harnesses").status_code == 401


async def test_drivers_report_usage(tmp_path):
    """Context fill and token counts reach the runner as Usage events."""
    events = await collect(
        FakeCodex().run(TurnRequest("echo hi", str(tmp_path)), allow(), TurnControl())
    )
    assert Usage(context_tokens=900, context_window=4000) in events
    drv = AcpDriver("t", "T", f"{sys.executable} {FAKES / 'fake_acp.py'}")
    events = await collect(drv.run(TurnRequest("x", str(tmp_path)), allow(), TurnControl()))
    assert Usage(context_tokens=1200, context_window=8000) in events
    assert Usage(input_tokens=7, output_tokens=3) in events


def test_fresh_prompt_prepends_history():
    """Only a fresh native session gets the handed-over history."""
    assert TurnRequest("hi", ".").fresh_prompt() == "hi"
    assert TurnRequest("hi", ".", history="H").fresh_prompt() == "H\n\nhi"


def test_acp_match_offered_handles_zcode_provider_migration():
    from team_bot.harness.acp import _match_offered

    offered = [
        "account:zai-individual-coding-plan\\GLM-5.4",
        "account:zai-individual-coding-plan\\GLM-5.3",
    ]
    assert (
        _match_offered("model", "builtin:bigmodel-coding-plan\\GLM-5.3", offered)
        == "account:zai-individual-coding-plan\\GLM-5.3"
    )
    assert (
        _match_offered("model", "account:bigmodel-individual-coding-plan\\GLM-5.4", offered)
        == "account:zai-individual-coding-plan\\GLM-5.4"
    )
    # Official prefix breaks ties over a custom provider offering the same model id.
    mixed = ["custom\\GLM-5.4", "account:zai-individual-coding-plan\\GLM-5.4"]
    assert (
        _match_offered("model", "builtin:bigmodel-coding-plan\\GLM-5.4", mixed)
        == "account:zai-individual-coding-plan\\GLM-5.4"
    )
    assert _match_offered("model", "other\\GLM-5.4", mixed) is None
    assert _match_offered("effort", "max", ["low", "high"]) is None


async def test_registry_passes_catalog_env_to_acp_driver_and_invalidates():
    seen: list[tuple[dict[str, str] | None, bool]] = []

    class ProbeAcp(AcpDriver):
        async def detect(self):
            from team_bot.harness.base import DriverStatus

            return DriverStatus(True, "0.18.0", "/fake/zcode", found=True)

        async def catalog(self, env=None, *, refresh=False):
            from team_bot.harness.base import Catalog, Option

            seen.append((env, refresh))
            tag = (env or {}).get("ZCODE_PROVIDER", "none")
            return Catalog([Option(f"{tag}\\GLM-5.4", "GLM-5.4")], [], f"{tag}\\GLM-5.4")

    provider = ["builtin:zai-coding-plan"]
    reg = HarnessRegistry(
        [ProbeAcp("zcode", "ZCode", "zcode-acp-server", session_catalog=True)],
        catalog_env=lambda name: {"ZCODE_PROVIDER": provider[0]} if name == "zcode" else {},
    )
    [first] = await reg.describe()
    assert first["models"][0]["id"] == "builtin:zai-coding-plan\\GLM-5.4"
    assert seen == [({"ZCODE_PROVIDER": "builtin:zai-coding-plan"}, False)]

    provider[0] = "builtin:bigmodel-coding-plan"
    reg.invalidate()
    [second] = await reg.describe(refresh=True)
    assert second["models"][0]["id"] == "builtin:bigmodel-coding-plan\\GLM-5.4"
    assert seen[-1] == ({"ZCODE_PROVIDER": "builtin:bigmodel-coding-plan"}, True)


def test_acp_inline_auth_error_detection():
    from team_bot.harness.acp import _extract_inline_auth_error, _is_auth_error_text

    real = (
        "\n⚠ UNAUTHENTICATED (code 401): Request had invalid authentication credentials. "
        "Expected OAuth 2 access token, login cookie or other valid authentication credential.\n"
    )
    extracted = _extract_inline_auth_error(real)
    assert extracted is not None and extracted.startswith("UNAUTHENTICATED (code 401):")
    assert _extract_inline_auth_error("\n⚠ 注意：不要删除数据库\n") is None
    assert _extract_inline_auth_error("解释为什么报 ⚠ UNAUTHENTICATED (code 401): ...") is None
    assert _is_auth_error_text("UNAUTHENTICATED (code 401): invalid authentication credentials")
    assert not _is_auth_error_text("network timeout")


async def test_acp_inline_401_retries_once_resuming_session(tmp_path):
    """A mid-turn inline 401 restarts the ACP process, resumes the session, and continues."""
    state_file = tmp_path / "attempt.txt"
    drv = AcpDriver("antigravity", "Antigravity", f"{sys.executable} {FAKES / 'fake_acp.py'}")
    req = TurnRequest(
        "build the report",
        str(tmp_path),
        env={
            "FAKE_LOAD_SESSION": "1",
            "FAKE_AUTH_ERROR": "inline_once",
            "FAKE_AUTH_STATE": str(state_file),
        },
    )
    events = await collect(drv.run(req, allow(), TurnControl()))
    # SessionId emitted once (not duplicated when resuming the same session).
    assert [e for e in events if isinstance(e, SessionId)] == [SessionId("s-1")]
    # Attempt 1's tool event was preserved, and the raw ⚠ 401 warning was NOT leaked as TextDelta.
    assert any(isinstance(e, ToolFinished) and e.id == "t-auth-1" and e.ok for e in events)
    streamed = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert "⚠ UNAUTHENTICATED" not in streamed
    assert "replayed-history" not in streamed
    assert any(isinstance(e, Thinking) and "401 UNAUTHENTICATED" in e.text for e in events)
    done = events[-1]
    assert isinstance(done, TurnDone)
    assert done.text.startswith("recovered;attempt=2;resumed=True;prompt=")
    # Continuation prompt is sent instead of re-sending the original prompt after tools ran.
    assert "build the report" not in done.text
    assert state_file.read_text().strip() == "2"


async def test_acp_persistent_inline_401_yields_turn_error(tmp_path):
    """If the retry also hits inline 401, the turn fails with TurnError instead of TurnDone."""
    state_file = tmp_path / "attempt.txt"
    drv = AcpDriver("antigravity", "Antigravity", f"{sys.executable} {FAKES / 'fake_acp.py'}")
    req = TurnRequest(
        "build the report",
        str(tmp_path),
        env={
            "FAKE_LOAD_SESSION": "1",
            "FAKE_AUTH_ERROR": "inline_always",
            "FAKE_AUTH_STATE": str(state_file),
        },
    )
    events = await collect(drv.run(req, allow(), TurnControl()))
    streamed = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert "⚠ UNAUTHENTICATED" not in streamed
    assert isinstance(events[-1], TurnError)
    assert "UNAUTHENTICATED (code 401)" in events[-1].message
    assert not events[-1].interrupted
    assert state_file.read_text().strip() == "2"


async def test_acp_inline_401_without_load_session_does_not_replay_after_tools(tmp_path):
    """When loadSession is unavailable after tools already ran, fail cleanly without retrying."""
    state_file = tmp_path / "attempt.txt"
    drv = AcpDriver("antigravity", "Antigravity", f"{sys.executable} {FAKES / 'fake_acp.py'}")
    req = TurnRequest(
        "send email",
        str(tmp_path),
        env={
            "FAKE_AUTH_ERROR": "inline_once",
            "FAKE_AUTH_STATE": str(state_file),
        },
    )
    events = await collect(drv.run(req, allow(), TurnControl()))
    assert isinstance(events[-1], TurnError)
    assert "UNAUTHENTICATED (code 401)" in events[-1].message
    assert state_file.read_text().strip() == "1"


async def test_acp_inline_401_flushes_if_normal_prose_follows(tmp_path):
    """A chunk starting with ⚠ UNAUTHENTICATED is flushed as normal text if more prose follows."""
    drv = AcpDriver("antigravity", "Antigravity", f"{sys.executable} {FAKES / 'fake_acp.py'}")
    req = TurnRequest(
        "explain the error",
        str(tmp_path),
        env={"FAKE_AUTH_ERROR": "prose_false_positive"},
    )
    events = await collect(drv.run(req, allow(), TurnControl()))
    assert isinstance(events[-1], TurnDone)
    assert "⚠ UNAUTHENTICATED (code 401)" in events[-1].text
    assert "上面是示例报错说明。" in events[-1].text


async def test_acp_rpc_401_before_progress_retries_with_original_prompt(tmp_path):
    """A pre-progress JSON-RPC 401 retries in a fresh process with the original prompt."""
    state_file = tmp_path / "attempt.txt"
    drv = AcpDriver("antigravity", "Antigravity", f"{sys.executable} {FAKES / 'fake_acp.py'}")
    req = TurnRequest(
        "hello world",
        str(tmp_path),
        env={
            "FAKE_LOAD_SESSION": "1",
            "FAKE_AUTH_ERROR": "rpc_once",
            "FAKE_AUTH_STATE": str(state_file),
        },
    )
    events = await collect(drv.run(req, allow(), TurnControl()))
    done = events[-1]
    assert isinstance(done, TurnDone)
    assert "attempt=2" in done.text and "prompt=hello world" in done.text
    assert state_file.read_text().strip() == "2"
