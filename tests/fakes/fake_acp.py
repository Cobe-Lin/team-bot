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
