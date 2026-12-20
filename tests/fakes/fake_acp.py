"""Minimal ACP agent used by driver tests."""

import json
import os
import sys

# FAKE_NO_MODEL mimics ZCode with no model chosen yet.
CONFIG = {
    "model": None if os.environ.get("FAKE_NO_MODEL") else "m-a",
    "thought": "low",
    "mode": os.environ.get("FAKE_INITIAL_MODE") or "default",
}
# FAKE_STALE_LOAD mimics a ZCode session saved under another provider: it loads,
# but prompting it fails because its model cannot be created.
STALE = bool(os.environ.get("FAKE_STALE_LOAD"))
LOAD_SESSION = STALE or bool(os.environ.get("FAKE_LOAD_SESSION"))
# FAKE_DYNAMIC_EFFORT mimics Antigravity narrowing thought levels for m-b.
DYNAMIC_EFFORT = bool(os.environ.get("FAKE_DYNAMIC_EFFORT"))


def config_options():
    efforts = (
        [{"value": "low", "name": "low"}]
        if DYNAMIC_EFFORT and CONFIG["model"] == "m-b"
        else [{"value": "low", "name": "low"}, {"value": "max", "name": "max"}]
    )
    opts = [
        {
            "id": "model",
            "category": "model",
            "type": "select",
            "currentValue": CONFIG["model"],
            "options": [
                {"value": "m-a", "name": "Model A"},
                {"value": "m-b", "name": "Model B"},
            ],
        },
        {
            "id": "thought",
            "category": "thought_level",
            "type": "select",
            "currentValue": CONFIG["thought"],
            "options": efforts,
        },
    ]
    if os.environ.get("FAKE_INITIAL_MODE"):
        opts.append(
            {
                "id": "mode",
                "category": "mode",
                "type": "select",
                "currentValue": CONFIG["mode"],
                "options": [
                    {"value": "default", "name": "Default"},
                    {"value": "auto", "name": "Auto"},
                ],
            }
        )
    return opts


def send(msg):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    return json.loads(line) if line else None


def update(sid, upd):
    send({"method": "session/update", "params": {"sessionId": sid, "update": upd}})


def _next_attempt() -> int:
    """Tracks invocation count across separate fake_acp subprocesses via a state file."""
    state_file = os.environ.get("FAKE_AUTH_STATE")
    if not state_file:
        return 1
    try:
        n = int(open(state_file, encoding="utf-8").read().strip()) + 1
    except FileNotFoundError:
        n = 1
    with open(state_file, "w", encoding="utf-8") as f:
        f.write(str(n))
    return n


AUTH_MODE = os.environ.get("FAKE_AUTH_ERROR", "")
AUTH_ATTEMPT = _next_attempt() if AUTH_MODE else 1
LOADED_SIDS: set[str] = set()
AUTH_401_CHUNK = (
    "\n⚠ UNAUTHENTICATED (code 401): Request had invalid authentication credentials. "
    "Expected OAuth 2 access token, login cookie or other valid authentication credential. "
    "See https://developers.google.com/identity/sign-in/web/devconsole-project.\n"
)


while (msg := read()) is not None:
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        send(
            {
                "id": mid,
                "result": {
                    "protocolVersion": 1,
                    "agentCapabilities": {"loadSession": LOAD_SESSION},
                },
            }
        )
    elif method == "session/new":
        send({"id": mid, "result": {"sessionId": "s-1", "configOptions": config_options()}})
    elif method == "session/load":
        sid = params.get("sessionId", "s-1")
        LOADED_SIDS.add(sid)
        if AUTH_MODE:
            # Replay an old message and old 401 warning during session/load to verify
            # the driver drops replayed history and does not re-trigger on it.
            update(
                sid,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "messageId": "m-replayed",
                    "content": {"type": "text", "text": "replayed-history"},
                },
            )
            update(
                sid,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "messageId": "m-replayed-err",
                    "content": {"type": "text", "text": AUTH_401_CHUNK},
                },
            )
        send({"id": mid, "result": {}})
    elif method == "session/prompt" and params["sessionId"] != "s-1":
        message = "ZCode turn failed: CONFIGURATION_ERROR Select a model before continuing"
        send({"id": mid, "error": {"code": -32603, "message": message}})
    elif method == "session/set_config_option":
        if (
            DYNAMIC_EFFORT
            and params["configId"] == "thought"
            and CONFIG["model"] == "m-b"
            and params["value"] == "max"
        ):
            send({"id": mid, "error": {"code": -32602, "message": "unsupported effort"}})
        else:
            CONFIG[params["configId"]] = params["value"]
            send({"id": mid, "result": {"configOptions": config_options()}})
    elif method == "session/prompt" and AUTH_MODE:
        sid = params["sessionId"]
        text = params["prompt"][0]["text"]
        if AUTH_MODE == "rpc_once" and AUTH_ATTEMPT == 1:
            send(
                {
                    "id": mid,
                    "error": {
                        "code": -32603,
                        "message": "UNAUTHENTICATED (code 401): invalid authentication credentials",
                    },
                }
            )
            continue
        if AUTH_MODE == "prose_false_positive":
            update(
                sid,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "messageId": "m-prose",
                    "content": {"type": "text", "text": AUTH_401_CHUNK},
                },
            )
            update(
                sid,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "messageId": "m-prose",
                    "content": {"type": "text", "text": "上面是示例报错说明。"},
                },
            )
            send({"id": mid, "result": {"stopReason": "end_turn"}})
            continue
        if AUTH_MODE in ("inline_once", "inline_always") and (
            AUTH_MODE == "inline_always" or AUTH_ATTEMPT == 1
        ):
            if AUTH_ATTEMPT == 1:
                tc = {
                    "toolCallId": "t-auth-1",
                    "title": "echo step1",
                    "kind": "execute",
                    "rawInput": {"command": "echo step1"},
                }
                update(sid, {"sessionUpdate": "tool_call", **tc, "status": "pending"})
                update(
                    sid,
                    {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "t-auth-1",
                        "status": "completed",
                        "rawOutput": {"output": "step1-ok"},
                    },
                )
            update(
                sid,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "messageId": f"m-err-{AUTH_ATTEMPT}",
                    "content": {"type": "text", "text": AUTH_401_CHUNK},
                },
            )
            send({"id": mid, "result": {"stopReason": "end_turn"}})
            continue
        # Recovered attempt!
        resumed = sid in LOADED_SIDS
        update(
            sid,
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": f"m-ok-{AUTH_ATTEMPT}",
                "content": {
                    "type": "text",
                    "text": f"recovered;attempt={AUTH_ATTEMPT};resumed={resumed};prompt={text}",
                },
            },
        )
        send({"id": mid, "result": {"stopReason": "end_turn"}})
    elif method == "session/prompt":
        text = params["prompt"][0]["text"]
        tc = {
            "toolCallId": "t1",
            "title": "rm -rf build",
            "kind": "execute",
            "rawInput": {"command": "rm -rf build"},
        }
        if os.environ.get("FAKE_MODE") == "build":  # ZCode-style: no useful kind
            tc = {**tc, "kind": "other", "_meta": {"claudeCode": {"toolName": "Bash"}}}
        update("s-1", {"sessionUpdate": "tool_call", **tc, "status": "pending"})
        send(
            {
                "id": 99,
                "method": "session/request_permission",
                "params": {
                    "sessionId": "s-1",
                    # ZCode-style bare toolCall: no kind, only id and title.
                    "toolCall": (
                        {"toolCallId": "t1", "title": "Bash: rm -rf build"}
                        if os.environ.get("FAKE_MODE") == "build"
                        else tc
                    ),
                    "options": [
                        {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "no", "name": "Reject", "kind": "reject_once"},
                    ],
                },
            }
        )
        while (reply := read()) is not None and reply.get("id") != 99:
            pass
        chosen = reply["result"]["outcome"].get("optionId")
        finished = {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t1",
            "status": "completed" if chosen == "yes" else "failed",
        }
        if os.environ.get("FAKE_RAW_OUTPUT"):
            finished["rawOutput"] = {"output": "raw-ok"}
        update("s-1", finished)
        mode_out = (
            CONFIG["mode"]
            if os.environ.get("FAKE_INITIAL_MODE")
            else os.environ.get("FAKE_MODE", "-")
        )
        update(
            "s-1",
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m-final",
                "content": {"type": "text", "text": "chose="},
            },
        )
        tail = (
            f"{chosen};has_instr={'<instructions>' in text}"
            f";cfg={CONFIG['model']}/{CONFIG['thought']}"
            f";mode={mode_out}"
            + (f";has_mem={'<memory_update>' in text}" if os.environ.get("FAKE_REPORT_MEM") else "")
        )
        update(
            "s-1",
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m-final",
                "content": {"type": "text", "text": tail},
            },
        )
        # ZCode-style end-of-turn replay: every finished message arrives once
        # more as a single complete chunk with the same messageId.
        update(
            "s-1",
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m-final",
                "content": {"type": "text", "text": f"chose={tail}"},
            },
        )
        update("s-1", {"sessionUpdate": "usage_update", "used": 1200, "size": 8000})
        send(
            {
                "id": mid,
                "result": {
                    "stopReason": "end_turn",
                    "usage": {"inputTokens": 7, "outputTokens": 3},
                },
            }
        )
