"""Minimal stand-in for `codex app-server` used by driver tests."""

import json
import sys

pending = {}
next_id = 1000


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    return json.loads(line) if line else None


def ask(method, params):
    global next_id
    next_id += 1
    send({"id": next_id, "method": method, "params": params})
    while True:
        msg = read()
        if msg is None:
            sys.exit(0)
        if msg.get("id") == next_id and "method" not in msg:
            return msg["result"]


while (msg := read()) is not None:
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        send({"id": mid, "result": {"userAgent": "fake"}})
    elif method == "model/list":
        send(
            {
                "id": mid,
                "result": {
                    "data": [
                        {
                            "id": "gpt-x",
                            "displayName": "GPT X",
                            "isDefault": True,
                            "defaultReasoningEffort": "medium",
                            "supportedReasoningEfforts": [
                                {"reasoningEffort": "low"},
                                {"reasoningEffort": "medium"},
                            ],
                        },
                    ]
                },
            }
        )
    elif method in ("thread/start", "thread/resume"):
        tid = params.get("threadId") or "thr-1"
        sys.stderr.write(json.dumps(params) + "\n")
        send({"id": mid, "result": {"thread": {"id": tid}}})
    elif method == "turn/start":
        text = params["input"][0]["text"]
        send({"id": mid, "result": {"turn": {"id": "turn-1", "status": "inProgress"}}})
        item = {"type": "commandExecution", "id": "c1", "command": text, "status": "inProgress"}
        send({"method": "item/started", "params": {"item": item}})
        decision = ask(
            "item/commandExecution/requestApproval",
            {"threadId": "thr-1", "turnId": "turn-1", "itemId": "c1", "command": text},
        )["decision"]
        status = "completed" if decision == "accept" else "declined"
        send(
            {
                "method": "item/completed",
                "params": {"item": {**item, "status": status, "aggregatedOutput": "out"}},
            }
        )
        send({"method": "item/agentMessage/delta", "params": {"delta": f"decision={decision}"}})
        usage = {"last": {"totalTokens": 900}, "modelContextWindow": 4000}
        send({"method": "thread/tokenUsage/updated", "params": {"tokenUsage": usage}})
        send(
            {
                "method": "turn/completed",
                "params": {"turn": {"id": "turn-1", "status": "completed"}},
            }
        )
