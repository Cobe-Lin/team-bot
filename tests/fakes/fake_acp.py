"""Minimal ACP agent used by driver tests."""

import json
import sys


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
                "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": False}},
            }
        )
    elif method == "session/new":
        send({"id": mid, "result": {"sessionId": "s-1"}})
    elif method == "session/prompt":
        text = params["prompt"][0]["text"]
        tc = {
            "toolCallId": "t1",
            "title": "rm -rf build",
            "kind": "execute",
            "rawInput": {"command": "rm -rf build"},
        }
        update("s-1", {"sessionUpdate": "tool_call", **tc, "status": "pending"})
        send(
            {
                "id": 99,
                "method": "session/request_permission",
                "params": {
                    "sessionId": "s-1",
                    "toolCall": tc,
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
        update(
            "s-1",
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "t1",
                "status": "completed" if chosen == "yes" else "failed",
            },
        )
        update(
            "s-1",
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {
                    "type": "text",
                    "text": f"chose={chosen};has_instr={'<instructions>' in text}",
                },
            },
        )
        send({"id": mid, "result": {"stopReason": "end_turn"}})
