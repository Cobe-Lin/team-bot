import sys
from pathlib import Path

from team_bot.harness.acp import AcpDriver
from team_bot.harness.base import (
    SessionId,
    TextDelta,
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


async def test_codex_catalog():
    cat = await FakeCodex().catalog()
    assert cat.default_model == "gpt-x"
    assert [e.id for e in cat.efforts] == ["low", "medium"]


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
